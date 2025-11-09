import json
import secrets
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse
import httpx
import asyncio
import base64
import requests
from integrations.integration_item import IntegrationItem
from redis_client import add_key_value_redis, get_value_redis, delete_key_redis


CLIENT_ID = '38df7228-69d4-4268-8b61-da00e5f1a57d'
CLIENT_SECRET = 'your_client_secre3e64b38d-7d8c-4e3d-b82e-6c7d2431830a'
REDIRECT_URI = 'http://localhost:8000/integrations/hubspot/oauth2callback'

authorization_url = 'https://app.hubspot.com/oauth/authorize'
token_url = 'https://api.hubapi.com/oauth/v1/token'

# Scopes needed for accessing contacts, companies, and deals
scopes = 'crm.objects.contacts.read crm.objects.companies.read crm.objects.deals.read'


async def authorize_hubspot(user_id, org_id):
    """
    Step 1 of OAuth: Create authorization URL and redirect user to HubSpot login
    """
    # Create a random state token for security (prevents CSRF attacks)
    state_data = {
        'state': secrets.token_urlsafe(32),
        'user_id': user_id,
        'org_id': org_id
    }
    
    # Convert state to JSON string
    encoded_state = json.dumps(state_data)
    
    # Store state in Redis temporarily (expires in 10 minutes)
    await add_key_value_redis(
        f'hubspot_state:{org_id}:{user_id}', 
        encoded_state, 
        expire=600
    )
    
    # Build the authorization URL that user will be redirected to
    auth_url = (
        f'{authorization_url}'
        f'?client_id={CLIENT_ID}'
        f'&redirect_uri={REDIRECT_URI}'
        f'&scope={scopes}'
        f'&state={encoded_state}'
    )
    
    return auth_url


async def oauth2callback_hubspot(request: Request):
    """
    Step 2 of OAuth: Handle callback from HubSpot after user approves
    Exchange authorization code for access token
    """
    # Check if user denied access
    if request.query_params.get('error'):
        raise HTTPException(
            status_code=400, 
            detail=request.query_params.get('error')
        )
    
    # Get the authorization code and state from the callback
    code = request.query_params.get('code')
    encoded_state = request.query_params.get('state')
    
    # Parse the state data
    state_data = json.loads(encoded_state)
    original_state = state_data.get('state')
    user_id = state_data.get('user_id')
    org_id = state_data.get('org_id')
    
    # Retrieve the saved state from Redis
    saved_state = await get_value_redis(f'hubspot_state:{org_id}:{user_id}')
    
    # Verify state matches (security check)
    if not saved_state or original_state != json.loads(saved_state).get('state'):
        raise HTTPException(status_code=400, detail='State does not match.')
    
    # Exchange authorization code for access token
    async with httpx.AsyncClient() as client:
        response, _ = await asyncio.gather(
            client.post(
                token_url,
                data={
                    'grant_type': 'authorization_code',
                    'code': code,
                    'redirect_uri': REDIRECT_URI,
                    'client_id': CLIENT_ID,
                    'client_secret': CLIENT_SECRET,
                },
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded',
                }
            ),
            # Delete the state from Redis (no longer needed)
            delete_key_redis(f'hubspot_state:{org_id}:{user_id}'),
        )
    
    # Store the credentials (access token, refresh token, etc.) in Redis
    await add_key_value_redis(
        f'hubspot_credentials:{org_id}:{user_id}', 
        json.dumps(response.json()), 
        expire=600
    )
    
    # Return HTML that closes the popup window
    close_window_script = """
    <html>
        <script>
            window.close();
        </script>
    </html>
    """
    return HTMLResponse(content=close_window_script)


async def get_hubspot_credentials(user_id, org_id):
    """
    Step 3: Retrieve stored credentials from Redis
    """
    # Get credentials from Redis
    credentials = await get_value_redis(f'hubspot_credentials:{org_id}:{user_id}')
    
    # Check if credentials exist
    if not credentials:
        raise HTTPException(status_code=400, detail='No credentials found.')
    
    # Parse JSON
    credentials = json.loads(credentials)
    
    # Delete credentials from Redis (one-time use)
    await delete_key_redis(f'hubspot_credentials:{org_id}:{user_id}')
    
    return credentials


def create_integration_item_metadata_object(response_json, item_type):
    """
    Helper function: Convert HubSpot API response to IntegrationItem format
    """
    # Extract properties from HubSpot response
    properties = response_json.get('properties', {})
    
    # Get relevant fields based on item type
    if item_type == 'contact':
        # For contacts, try to get firstname and lastname
        name = f"{properties.get('firstname', '')} {properties.get('lastname', '')}".strip()
        if not name:
            name = properties.get('email', 'Unnamed Contact')
    elif item_type == 'company':
        # For companies, get company name
        name = properties.get('name', 'Unnamed Company')
    elif item_type == 'deal':
        # For deals, get deal name
        name = properties.get('dealname', 'Unnamed Deal')
    else:
        name = 'Unknown'
    
    # Create IntegrationItem object
    integration_item = IntegrationItem(
        id=response_json.get('id'),
        type=item_type,
        name=name,
        creation_time=properties.get('createdate'),
        last_modified_time=properties.get('lastmodifieddate') or properties.get('hs_lastmodifieddate'),
    )
    
    return integration_item


async def get_items_hubspot(credentials):
    """
    Part 2: Fetch contacts, companies, and deals from HubSpot
    """
    # Parse credentials to get access token
    credentials = json.loads(credentials)
    access_token = credentials.get('access_token')
    
    # Set up headers with Bearer token
    headers = {
        'Authorization': f'Bearer {access_token}',
        'Content-Type': 'application/json'
    }
    
    # List to store all integration items
    list_of_integration_items = []
    
    # Define the endpoints to fetch data from
    endpoints = {
        'contact': 'https://api.hubapi.com/crm/v3/objects/contacts',
        'company': 'https://api.hubapi.com/crm/v3/objects/companies',
        'deal': 'https://api.hubapi.com/crm/v3/objects/deals'
    }
    
    # Fetch data from each endpoint
    for item_type, endpoint_url in endpoints.items():
        try:
            # Make GET request to HubSpot API
            response = requests.get(endpoint_url, headers=headers)
            
            # Check if request was successful
            if response.status_code == 200:
                data = response.json()
                results = data.get('results', [])
                
                # Convert each result to IntegrationItem
                for item in results:
                    integration_item = create_integration_item_metadata_object(item, item_type)
                    list_of_integration_items.append(integration_item)
                
                print(f'Successfully fetched {len(results)} {item_type}s from HubSpot')
            else:
                print(f'Error fetching {item_type}s: {response.status_code} - {response.text}')
        
        except Exception as e:
            print(f'Exception while fetching {item_type}s: {str(e)}')
    
    # Print the complete list for debugging
    print(f'\nTotal items fetched: {len(list_of_integration_items)}')
    print(f'Integration items: {list_of_integration_items}')
    
    return list_of_integration_items
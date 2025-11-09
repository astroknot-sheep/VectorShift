import { useState } from 'react';
import {
    Box,
    Button,
} from '@mui/material';
import axios from 'axios';

export const HubSpotIntegration = ({ user, org, integrationParams, setIntegrationParams }) => {
    const [isAuthorizing, setIsAuthorizing] = useState(false);

    const handleAuthorize = async () => {
        setIsAuthorizing(true);
        try {
            const formData = new FormData();
            formData.append('user_id', user);
            formData.append('org_id', org);
            
            const response = await axios.post(
                'http://localhost:8000/integrations/hubspot/authorize',
                formData
            );
            
            const authUrl = response.data;
            
            // Open OAuth popup
            const width = 600;
            const height = 700;
            const left = window.screen.width / 2 - width / 2;
            const top = window.screen.height / 2 - height / 2;
            
            const popup = window.open(
                authUrl,
                'HubSpot OAuth',
                `width=${width},height=${height},left=${left},top=${top}`
            );
            
            // Poll to check if popup is closed
            const checkPopup = setInterval(async () => {
                if (!popup || popup.closed) {
                    clearInterval(checkPopup);
                    
                    // Fetch credentials after popup closes
                    try {
                        const credFormData = new FormData();
                        credFormData.append('user_id', user);
                        credFormData.append('org_id', org);
                        
                        const credResponse = await axios.post(
                            'http://localhost:8000/integrations/hubspot/credentials',
                            credFormData
                        );
                        
                        setIntegrationParams({
                            type: 'HubSpot',
                            credentials: credResponse.data
                        });
                        
                        alert('HubSpot connected successfully!');
                    } catch (error) {
                        console.error('Error getting credentials:', error);
                        alert('Failed to get credentials. Please try again.');
                    }
                    
                    setIsAuthorizing(false);
                }
            }, 500);
            
        } catch (error) {
            console.error('Error authorizing HubSpot:', error);
            alert(error?.response?.data?.detail || 'Failed to authorize HubSpot');
            setIsAuthorizing(false);
        }
    };

    return (
        <Box display='flex' justifyContent='center' alignItems='center' flexDirection='column' sx={{ mt: 2 }}>
            <Button
                onClick={handleAuthorize}
                variant='contained'
                disabled={isAuthorizing}
            >
                {isAuthorizing ? 'Authorizing...' : 'Connect HubSpot'}
            </Button>
        </Box>
    );
};
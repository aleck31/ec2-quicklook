from typing import Dict, Optional

import boto3

from chalicelib.log import logger
from chalicelib.sdk import EC2Client, PricingClient


_PRICING_CLIENT: Optional[PricingClient] = None
# Kept per region so each EC2Client's method caches survive across requests
_EC2_CLIENTS: Dict[str, EC2Client] = {}


def get_pricing_client(region: str = 'ap-south-1') -> PricingClient:
    """Get the cached pricing client (ap-south-1 endpoint by default)"""
    global _PRICING_CLIENT
    if _PRICING_CLIENT is None:
        logger.debug(f"Initializing new pricing client for region: {region}")
        _PRICING_CLIENT = PricingClient(boto3.client('pricing', region_name=region))
    return _PRICING_CLIENT


def get_ec2_client(region: str = 'ap-southeast-1') -> EC2Client:
    """Get the cached EC2Client for a region"""
    if region not in _EC2_CLIENTS:
        _EC2_CLIENTS[region] = EC2Client(region)
    return _EC2_CLIENTS[region]

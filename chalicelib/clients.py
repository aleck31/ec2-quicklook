import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import boto3
from botocore import UNSIGNED
from botocore.config import Config

from chalicelib.log import logger
from chalicelib.models import AWSServiceError, EC2ServiceError
from chalicelib.sdk import EC2Client, PricingClient


CN_REGIONS = ('cn-north-1', 'cn-northwest-1')
CN_STS_AUDIENCE = 'sts.amazonaws.com.cn'
CN_CREDENTIALS_REFRESH_MARGIN = timedelta(minutes=5)

_PRICING_CLIENT: Optional[PricingClient] = None
# region -> (client, credential expiration; None for clients using the function's own role)
_EC2_CLIENTS: Dict[str, Tuple[EC2Client, Optional[datetime]]] = {}


def get_pricing_client(region: str = 'ap-south-1') -> PricingClient:
    """Get the cached pricing client (ap-south-1 endpoint by default)"""
    global _PRICING_CLIENT
    if _PRICING_CLIENT is None:
        logger.debug(f"Initializing new pricing client for region: {region}")
        _PRICING_CLIENT = PricingClient(boto3.client('pricing', region_name=region))
    return _PRICING_CLIENT


def get_cn_credentials(region: str) -> Dict[str, Any]:
    """Exchange a web identity token from this account for temporary China-region credentials"""
    try:
        role_arn = os.environ.get('CN_ROLE_ARN')
        if not role_arn:
            raise ValueError("CN_ROLE_ARN environment variable not set")

        # GetWebIdentityToken is not served by the STS global endpoint
        lab_sts = boto3.client('sts', region_name=os.environ.get('AWS_REGION', 'ap-southeast-1'))
        token = lab_sts.get_web_identity_token(
            Audience=[CN_STS_AUDIENCE], SigningAlgorithm='RS256', DurationSeconds=300
        )['WebIdentityToken']

        # Unsigned: the token is the proof, this function has no aws-cn credentials
        cn_sts = boto3.client('sts', region_name=region, config=Config(signature_version=UNSIGNED))
        return cn_sts.assume_role_with_web_identity(
            RoleArn=role_arn, RoleSessionName='ec2-quicklook',
            WebIdentityToken=token, DurationSeconds=3600
        )['Credentials']
    except Exception as e:
        logger.error(f"Failed to get China region credentials: {str(e)}")
        raise AWSServiceError("Failed to access China region credentials", "STS")


def _is_expiring(expiration: Optional[datetime]) -> bool:
    return expiration is not None and datetime.now(timezone.utc) >= expiration - CN_CREDENTIALS_REFRESH_MARGIN


def _create_ec2_client(region: str) -> Tuple[EC2Client, Optional[datetime]]:
    if region not in CN_REGIONS:
        return EC2Client(boto3.client('ec2', region_name=region)), None
    creds = get_cn_credentials(region)
    boto3_client = boto3.client(
        'ec2', region_name=region,
        aws_access_key_id=creds['AccessKeyId'],
        aws_secret_access_key=creds['SecretAccessKey'],
        aws_session_token=creds['SessionToken']
    )
    return EC2Client(boto3_client), creds['Expiration']


def get_ec2_client(region: str = 'ap-southeast-1') -> EC2Client:
    """Get the cached EC2 client for a region, rebuilding it before temporary credentials expire"""
    cached = _EC2_CLIENTS.get(region)
    if cached and not _is_expiring(cached[1]):
        logger.debug(f"Using cached EC2 client for region: {region}")
        return cached[0]

    try:
        logger.debug(f"Initializing new EC2 client for region: {region}")
        _EC2_CLIENTS[region] = _create_ec2_client(region)
    except Exception as e:
        logger.error(f"Failed to initialize EC2 client: {str(e)}")
        raise EC2ServiceError("Failed to initialize EC2 service")
    return _EC2_CLIENTS[region][0]

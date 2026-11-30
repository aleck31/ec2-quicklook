import boto3
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from botocore import UNSIGNED
from botocore.config import Config
from chalicelib.sdk import PricingClient, EC2Client
from chalicelib.models import (
    AWSServiceError, EC2ServiceError, PricingServiceError,
    InstanceProductParams, VolumeProductParams
)
from chalice.app import Response, BadRequestError
from chalicelib.webui.view import list_ec2_regions
from chalicelib.log import logger
from . import bp


CN_REGIONS = ('cn-north-1', 'cn-northwest-1')
CN_STS_AUDIENCE = 'sts.amazonaws.com.cn'
CN_CREDENTIALS_REFRESH_MARGIN = timedelta(minutes=5)

_PRICING_CLIENT = None
_EC2_CLIENT = None
_EC2_CLIENT_EXPIRATION: Optional[datetime] = None

def get_cache_headers(max_age: int = 3600) -> Dict[str, str]:
    """Generate cache control headers with specified max age"""
    expires = datetime.now() + timedelta(seconds=max_age)
    return {
        'Cache-Control': f'public, max-age={max_age}',
        'Expires': expires.strftime('%a, %d %b %Y %H:%M:%S GMT'),
        'Content-Type': 'application/json'
    }


def get_pricing_client(region: str = 'ap-south-1') -> PricingClient:
    """
    Get cached pricing client instance form ap-south-1 endpoint
    """
    global _PRICING_CLIENT
    if _PRICING_CLIENT is None:
        logger.debug(f"Initializing new pricing client for region: {region}")
        _PRICING_CLIENT = PricingClient(
            boto3.client('pricing', region_name=region)
        )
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


def is_cached_ec2_client_valid(region: str) -> bool:
    """Whether the cached client serves this region and its credentials are not about to expire"""
    if _EC2_CLIENT is None or _EC2_CLIENT.region != region:
        return False
    if _EC2_CLIENT_EXPIRATION is None:
        return True
    return datetime.now(timezone.utc) < _EC2_CLIENT_EXPIRATION - CN_CREDENTIALS_REFRESH_MARGIN


def get_ec2_client(region: str = 'ap-southeast-1') -> EC2Client:
    """Get cached EC2 client instance"""
    global _EC2_CLIENT, _EC2_CLIENT_EXPIRATION

    if is_cached_ec2_client_valid(region):
        logger.debug(f"Using cached EC2 client for region: {region}")
        return _EC2_CLIENT

    try:
        logger.debug(f"Initializing new EC2 client for region: {region}")
        if region in CN_REGIONS:
            creds = get_cn_credentials(region)
            boto3_client = boto3.client(
                'ec2', region_name=region,
                aws_access_key_id=creds['AccessKeyId'],
                aws_secret_access_key=creds['SecretAccessKey'],
                aws_session_token=creds['SessionToken']
            )
            expiration = creds['Expiration']
        else:
            boto3_client = boto3.client('ec2', region_name=region)
            expiration = None
        _EC2_CLIENT = EC2Client(boto3_client)
        _EC2_CLIENT_EXPIRATION = expiration
    except Exception as e:
        logger.error(f"Failed to initialize EC2 client: {str(e)}")
        raise EC2ServiceError("Failed to initialize EC2 service")
    return _EC2_CLIENT


@bp.route('/product/instance', methods=['GET'], cors=True, authorizer=None)
def get_product_instance() -> Response:
    """Get EC2 instance product information"""
    query = bp.current_request.query_params    
    if not query:
        logger.warning("Missing query parameters for product instance request")
        raise BadRequestError('Incorrect query parameter')
    
    try:
        pclient = get_pricing_client()
        # Only include required parameters
        params: InstanceProductParams = {
            'region': query['region'],
            'typesize': query['typesize'],
            'op': query['op']
        }
        logger.debug(f"Getting product instance usging params: {params}")
        # Only add optional parameters if they have non-empty values
        if query.get('option'):
            params['option'] = query['option']
        if query.get('tenancy'):
            params['tenancy'] = query['tenancy']
            
        resp = pclient.get_product_instance(params)
        return Response(
            body=resp,
            headers=get_cache_headers()
        )
    except (EC2ServiceError, PricingServiceError) as ex:
        status_code = 400 if ex.error_code in ['INVALID_PARAMS', 'NOT_FOUND'] else 500
        return Response(
            body={'error': ex.service, 'message': str(ex), 'code': ex.error_code},
            status_code=status_code,
            headers={'Content-Type': 'application/json'}
        )
    except Exception as ex:
        logger.error(f"Unexpected error: {str(ex)}")
        return Response(
            body={'error': 'InternalServerError', 'message': str(ex)},
            status_code=500,
            headers={'Content-Type': 'application/json'}
        )


@bp.route('/product/volume', methods=['GET'], cors=True, authorizer=None)
def get_product_volume() -> Response:
    """Get EBS volume product information"""
    query = bp.current_request.query_params
    if not query:
        logger.warning("Missing query parameters for product volume request")
        raise BadRequestError('Incorrect query parameter')
     
    try:
        logger.debug(f"Getting product volume info for region: {query.get('region')}, type: {query.get('type')}")
        pclient = get_pricing_client()
        # Only include required parameters
        params: VolumeProductParams = {
            'region': query['region'],
            'type': query['type'],
            'size': query['size']
        }
        # Only add optional parameters if they have non-empty values
        if query.get('option'):
            params['option'] = query['option']
            
        resp = pclient.get_product_volume(params)
        return Response(
            body=resp,
            headers=get_cache_headers()
        )
    except (EC2ServiceError, PricingServiceError) as ex:
        status_code = 400 if ex.error_code in ['INVALID_PARAMS', 'NOT_FOUND'] else 500
        return Response(
            body={'error': ex.service, 'message': str(ex), 'code': ex.error_code},
            status_code=status_code,
            headers={'Content-Type': 'application/json'}
        )
    except Exception as ex:
        logger.error(f"Unexpected error: {str(ex)}")
        return Response(
            body={'error': 'InternalServerError', 'message': str(ex)},
            status_code=500,
            headers={'Content-Type': 'application/json'}
        )


@bp.route('/instance/{res}', methods=['GET'], cors=True, authorizer=None)
def get_param_list(res: str) -> Response:
    """Get EC2 instance parameters"""
    query = bp.current_request.query_params or {}
    
    try:
        # Handle endpoints using pattern matching
        match res:
            # Endpoints that don't require query parameters
            case 'regions':
                resp = list_ec2_regions()
            case 'operations':
                eclient = get_ec2_client('us-east-1')  # Default region for operations
                resp = eclient.list_usage_operations()
            case 'categories':
                eclient = get_ec2_client('us-east-1')  # Default region for categories
                resp = eclient.list_instance_categories()
            case 'voltypes':
                pclient = get_pricing_client()
                resp = pclient.get_attribute_values(
                    service_code='AmazonEC2',
                    attribute_name='volumeApiName'
                ).get('data', [])
                # Remove unsupported volume types
                resp = [v for v in resp if v not in ['sc1', 'st1']]

            # Endpoints that require query parameters
            case 'family' | 'sizes' | 'detail':
                if not query:
                    logger.warning(f"Missing query parameters for instance {res} request")
                    raise BadRequestError('incorrect query parameter')

                logger.debug(f"Getting instance {res} for region: {query.get('region')}")
                eclient = get_ec2_client(query.get('region'))
                
                match res:
                    case 'family':  # /instance/family?region=xx&arch=xx&category=xx
                        resp = eclient.list_instance_family(
                            architecture=query['arch']
                        )
                        # Filter by category if provided
                        if query.get('category'):
                            resp = [f for f in resp if f['category'] == query['category']]
                    case 'sizes':  # /instance/sizes?region=xx&arch=xx&family=xx
                        resp = eclient.get_instance_sizes(
                            architecture=query['arch'],
                            instance_type=query.get('family', 'all')
                        )
                    case 'detail':  # /instance/detail?region=xx&type=xx
                        resp = eclient.get_instance_detail(
                            instance_type=query['type']
                        )

            case _:
                logger.error(f"Invalid resource type requested: {res}")
                raise EC2ServiceError(
                    f"Invalid resource type: {res}",
                    error_code="INVALID_RESOURCE"
                )

        # Use longer cache duration (24 hours) for relatively static data
        max_age = 86400 if res in ['regions', 'operations', 'categories', 'voltypes', 'sizes', 'detail'] else 3600
        return Response(
            body=resp,
            headers=get_cache_headers(max_age)
        )
    
    except (EC2ServiceError, PricingServiceError) as ex:
        status_code = 400 if ex.error_code in ['INVALID_PARAMS', 'NOT_FOUND'] else 500
        return Response(
            body={'error': ex.service, 'message': str(ex), 'code': ex.error_code},
            status_code=status_code,
            headers={'Content-Type': 'application/json'}
        )
    except Exception as ex:
        logger.error(f"Unexpected error: {str(ex)}")
        return Response(
            body={'error': 'InternalServerError', 'message': str(ex)},
            status_code=500,
            headers={'Content-Type': 'application/json'}
        )

from datetime import datetime, timedelta
from typing import Dict
from chalicelib.catalog import accelerator_summary, load_instance_types
from chalicelib.clients import get_ec2_client, get_pricing_client
from chalicelib.models import (
    EC2ServiceError, PricingServiceError,
    InstanceProductParams, VolumeProductParams
)
from chalice.app import Response, BadRequestError
from chalicelib.webui.view import list_ec2_regions
from chalicelib.log import logger
from . import bp


def instance_accelerator(region: str, instance_type: str, memory: str = None):
    """Accelerator from the instance type snapshot plus its memory as the Pricing API lists it
    (EC2 reports implausible Trainium2 memory); None when the type has none or no snapshot exists"""
    try:
        detail = load_instance_types(region).get(instance_type)
    except EC2ServiceError:
        return None
    accelerator = accelerator_summary(detail) if detail else None
    if accelerator and memory and memory != 'NA':
        accelerator['summary'] += f' · {memory}'
    return accelerator


def get_cache_headers(max_age: int = 3600) -> Dict[str, str]:
    """Generate cache control headers with specified max age"""
    expires = datetime.now() + timedelta(seconds=max_age)
    return {
        'Cache-Control': f'public, max-age={max_age}',
        'Expires': expires.strftime('%a, %d %b %Y %H:%M:%S GMT'),
        'Content-Type': 'application/json'
    }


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
        resp['accelerator'] = instance_accelerator(params['region'], params['typesize'], resp['hardwareSpecs'].get('gpuMemory'))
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
        if query.get('az'):
            if query['az'] not in ('single-az', 'multi-az-1'):
                raise PricingServiceError('az must be single-az or multi-az-1', error_code='INVALID_PARAMS')
            params['az'] = query['az']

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
                    case 'family':  # /instance/family?region=xx[&arch=xx&category=xx]
                        resp = eclient.list_instance_family(
                            architecture=query.get('arch')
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

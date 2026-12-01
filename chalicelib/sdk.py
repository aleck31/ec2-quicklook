import ast
import time
from functools import lru_cache, wraps
import boto3
from typing import Dict, List, Any, Callable, Optional, TypeVar, cast
from chalicelib.catalog import load_instance_types
from chalicelib.config import load_config
from chalicelib.models import (
    EC2ServiceError, PricingServiceError,
    ProductResponse, InstanceProductParams, VolumeProductParams
)
from chalicelib.log import logger


# Define EC2 Product Page URLs
INSTANCE_TYPE_URL = 'https://aws.amazon.com/cn/ec2/instance-types/'
VOLUME_TYPE_URL = 'https://aws.amazon.com/cn/ebs/volume-types/'

# EBS volume size range in GiB, from https://docs.aws.amazon.com/ebs/latest/userguide/ebs-volume-types.html
VOLUME_SIZE_LIMITS_GIB = {
    'gp3': (1, 65536), 'gp2': (1, 16384), 'io2': (4, 65536), 'io1': (4, 16384),
    'st1': (125, 16384), 'sc1': (125, 16384), 'standard': (1, 1024),
}


# Volume types with a Multi-AZ price (ebsAzConfiguration=multi-az-1); not offered in every region
MULTI_AZ_VOLUME_TYPES = ('gp3', 'io2')


def volume_products_for_az(price_list: List[str], az: str = 'single-az') -> List[str]:
    """Keep EBS products of one AZ configuration; China regions omit the attribute and are single-AZ"""
    return [item for item in price_list
            if ast.literal_eval(item)['product']['attributes'].get('ebsAzConfiguration', 'single-az') == az]


# Shown beside each volume type; 'legacy' follows AWS's "Previous generation volumes" list
VOLUME_TYPE_INFO = {
    'gp3': {'note': 'General Purpose SSD'}, 'gp2': {'note': 'General Purpose SSD, IOPS by size'},
    'io2': {'note': 'Provisioned IOPS SSD, Block Express'}, 'io1': {'note': 'Provisioned IOPS SSD'},
    'gp3a': {'note': 'General Purpose SSD, Adaptive'}, 'io2a': {'note': 'Provisioned IOPS SSD, Adaptive'},
    'st1': {'note': 'Throughput Optimized HDD'}, 'sc1': {'note': 'Cold HDD'},
    'standard': {'note': 'Magnetic', 'legacy': True},
}


def validate_volume_size(volume_type: str, size: str) -> int:
    """Volume size as an integer within the type's range; raises INVALID_PARAMS otherwise"""
    low, high = VOLUME_SIZE_LIMITS_GIB.get(volume_type, (1, None))
    try:
        value = int(size)
    except (TypeError, ValueError):
        raise PricingServiceError(f"Volume size must be a whole number of GiB, got {size!r}", error_code="INVALID_PARAMS")
    if value < low or (high is not None and value > high):
        limit = f"{low}-{high}" if high is not None else f"at least {low}"
        raise PricingServiceError(f"{volume_type} volume size must be {limit} GiB, got {value}", error_code="INVALID_PARAMS")
    return value

# Define a generic type for the function
T = TypeVar('T')

def timed_lru_cache(seconds: int, maxsize: int = 128):
    """LRU Cache decorator with timeout
    
    Args:
        seconds: Number of seconds to keep entries in cache
        maxsize: Maximum cache size (default: 128)
        
    Returns:
        Decorated function with timed cache
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        # Create cache with timeout
        func = lru_cache(maxsize=maxsize)(func)
        func.lifetime = seconds
        func.expiration = time.time() + seconds
        
        @wraps(func)
        def wrapper(*args, **kwargs):
            if time.time() > func.expiration:
                func.cache_clear()
                func.expiration = time.time() + func.lifetime
                logger.debug(f"Cache cleared for {func.__name__} due to expiration")
            return func(*args, **kwargs)
        
        wrapper.cache_info = func.cache_info
        wrapper.cache_clear = func.cache_clear
        return cast(Callable[..., T], wrapper)
    
    return decorator


class EC2Client:
    """EC2 instance data for one region, read from app config and the daily instance type snapshot"""
    def __init__(self, region: str) -> None:
        self.region = region
        logger.debug(f"Initialized EC2Client for region: {self.region}")

    @timed_lru_cache(seconds=86400, maxsize=128)  # Cache for 24 hours since this rarely changes
    def list_usage_operations(self) -> Dict[str, Any]:
        """List EC2 usage operations with caching"""
        try:
            return load_config('operation')
        except Exception as ex:
            logger.error(f"Failed to load operations config: {str(ex)}")
            raise EC2ServiceError(f"Failed to load operations config: {str(ex)}")

    @timed_lru_cache(seconds=86400, maxsize=128)  # Cache for 24 hours since categories rarely change
    def list_instance_categories(self) -> List[Dict[str, Any]]:
        """List EC2 instance categories"""
        try:
            instance_list = load_config('instance')
            categories = {}
            
            for family in instance_list:
                if family['category'] not in categories:
                    categories[family['category']] = {
                        'category': family['category'],
                        'description': family['description'],
                        'display_name': family['display_name']
                    }
            
            return list(categories.values())
        except Exception as ex:
            logger.error(f"Failed to load instance categories: {str(ex)}")
            raise EC2ServiceError(f"Failed to load instance categories: {str(ex)}")

    def list_instance_family(self, architecture: Optional[str] = None) -> List[Dict[str, Any]]:
        """Regional snapshot families with optional architecture filtering and config metadata"""
        try:
            metadata = {
                instance['name']: {
                    'category': category['category'],
                    'note': instance['note'],
                    'retired': bool(instance.get('retired', False))
                }
                for category in load_config('instance')
                for instance in category['family']
            }
            families = {}
            for instance_type, detail in load_instance_types(self.region).items():
                name = instance_type.split('.')[0]
                processor = detail.get('ProcessorInfo', {})
                architectures = processor.get('SupportedArchitectures', [])
                vendor = processor.get('Manufacturer', '')
                if name.startswith('mac') or vendor == 'Apple' or not architectures:
                    continue
                if architecture is not None and architecture not in architectures:
                    continue
                if name not in families:
                    families[name] = {
                        **metadata.get(name, {'category': 'other', 'note': '', 'retired': False}),
                        'name': name,
                        'architecture': architectures[0],
                        'vendor': vendor,
                        'currentGeneration': bool(detail.get('CurrentGeneration'))
                    }

            family_list = [families[name] for name in sorted(families)]
            logger.debug(f"Filtered family list for {architecture}: {len(family_list)}")
            return family_list
        except Exception as ex:
            logger.error(f"Failed to load instance families: {str(ex)}")
            raise EC2ServiceError(f"Failed to load instance families: {str(ex)}")

    def get_instance_sizes(self, architecture: str, instance_type: str) -> List[Dict[str, str]]:
        """Sizes for an architecture, optionally limited to one family ('all' for every family)"""
        sizes = [
            {'instanceType': name, 'instanceFamily': name.split('.')[0], 'currentGeneration': bool(detail.get('CurrentGeneration'))}
            for name, detail in load_instance_types(self.region).items()
            if architecture in detail['ProcessorInfo']['SupportedArchitectures']
            and instance_type in ('all', name.split('.')[0])
        ]
        return sorted(sizes, key=lambda x: x['instanceType'])

    def get_instance_detail(self, instance_type: str) -> Dict[str, Any]:
        """DescribeInstanceTypes entry for one instance type"""
        detail = load_instance_types(self.region).get(instance_type)
        if detail is None:
            raise EC2ServiceError(f"Instance type {instance_type} not found in {self.region}", error_code="NOT_FOUND")
        return detail


class PricingClient:
    """Client for AWS Pricing operations"""
    def __init__(self, boto3_client) -> None:
        self._boto3_client = boto3_client
        logger.debug("Initialized PricingClient")

    #SDK: https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/pricing.html#Pricing.Client.describe_services
    @timed_lru_cache(seconds=86400, maxsize=128)  # Cache for 24 hours since service codes rarely change
    def get_service_codes(self) -> Dict[str, Any]:
        """Get AWS service codes with caching"""
        try:
            logger.debug("Retrieving AWS service codes")
            service_codes = []
            describe_args = {}
            while True:
                describe_result = self._boto3_client.describe_services(
                    **describe_args,
                    # FormatVersion='string',
                    # NextToken='string',
                    # MaxResults=100
                )
                service_codes.extend(
                    [s['ServiceCode'] for s in describe_result['Services']]
                )
                if 'NextToken' not in describe_result:
                    break
                describe_args['NextToken'] = describe_result['NextToken']
            
            logger.debug(f"Found {len(service_codes)} service codes")
            return {
                'count': len(service_codes),
                'data': service_codes
            }
        except Exception as ex:
            logger.error(f"Failed to get service codes: {str(ex)}")
            raise PricingServiceError(f"Failed to get service codes: {str(ex)}")

    @timed_lru_cache(seconds=86400, maxsize=128)  # Cache for 24 hours since attributes rarely change
    def get_service_attributes(self, service_code: str = 'AmazonEC2') -> Dict[str, Any]:
        """Get service attributes with caching"""
        try:
            resp = self._boto3_client.describe_services(
                ServiceCode=service_code
            )
            services = resp.get('Services', [])
            
            if not services:
                logger.warning(f"Service not found: {service_code}")
                raise PricingServiceError(f"Service {service_code} not found")
                
            attributes = services[0].get('AttributeNames', [])
            return {
                'count': len(attributes),
                'data': attributes
            }
        except Exception as ex:
            logger.error(f"Failed to get service attributes: {str(ex)}")
            raise PricingServiceError(f"Failed to get service attributes: {str(ex)}")

    @timed_lru_cache(seconds=86400, maxsize=128)  # Cache for 24 hours since values rarely change
    def get_attribute_values(
        self,
        service_code: str = 'AmazonEC2',
        attribute_name: str = 'instanceType'
    ) -> Dict[str, Any]:
        """Get attribute values with caching"""
        try:
            values = []
            describe_args = {
                    'ServiceCode' : service_code,
                    'AttributeName' : attribute_name,
            }
            while True:        
                response = self._boto3_client.get_attribute_values(
                    **describe_args
                )
                values.extend(
                    [a['Value'] for a in response['AttributeValues']]
                )
                if 'NextToken' not in response:
                    break
                describe_args['NextToken'] = response['NextToken']
            
            return {
                'count': len(values),
                'data': values
            }
        
        except Exception as ex:
            logger.error(f"Failed to get attribute values: {str(ex)}")
            raise PricingServiceError(f"Failed to get attribute values: {str(ex)}")

    def get_product_instance(self, params: InstanceProductParams) -> ProductResponse:
        """Get EC2 instance Attributes and ListPrice [unit: Month]"""
        try:
            # Build required filters
            filters = [
                {'Type': 'TERM_MATCH', 'Field': 'locationType', 'Value': 'AWS Region'},
                {'Type': 'TERM_MATCH', 'Field': 'ServiceCode', 'Value': 'AmazonEC2'},
                # {'Type': 'TERM_MATCH', 'Field': 'productFamily', 'Value': 'Compute Instance'},
                {'Type': 'TERM_MATCH', 'Field': 'capacitystatus', 'Value': 'Used'},  # standard on-demand, not the unused-reservation SKU
                {'Type': 'TERM_MATCH', 'Field': 'RegionCode', 'Value': params['region']},
                {'Type': 'TERM_MATCH', 'Field': 'instanceType', 'Value': params['typesize']},
                {'Type': 'TERM_MATCH', 'Field': 'operation', 'Value': params['op']},
                # {'Type': 'TERM_MATCH', 'Field': 'operatingSystem', 'Value': 'Linux'},
                # {'Type': 'TERM_MATCH', 'Field': 'preInstalledSw', 'Value': 'NA'},
                {'Type': 'TERM_MATCH', 'Field': 'marketoption','Value': params.get('option', 'OnDemand')},
                {'Type': 'TERM_MATCH', 'Field': 'tenancy', 'Value': params.get('tenancy', 'Shared')}
            ]

            result = self._boto3_client.get_products(
                ServiceCode='AmazonEC2',
                Filters=filters
            )

            price_list = result.get('PriceList', [])
            if not price_list:
                raise PricingServiceError(f"No price listed for {params['typesize']} in {params['region']}", error_code="NOT_FOUND")
            if len(price_list) != 1:
                logger.warning("Invalid parameter combination for product instance")
                raise PricingServiceError('Invalid parameter combination', error_code="INVALID_PARAMS")

            # Convert the string to a dictionary using ast.literal_eval()
            result_dict = ast.literal_eval(price_list[0])
            attributes = result_dict['product']['attributes']
            
            # Extract and organize product information
            product_info = {
                'productMeta': {
                    'instanceFamily': attributes['instanceFamily'],
                    'currentGeneration': attributes['currentGeneration'],
                    'introduceUrl': f"{INSTANCE_TYPE_URL}{params['typesize'].split('.')[0]}",
                    'regionCode': attributes['regionCode'],
                    'location': attributes['location'],
                    'tenancy': attributes['tenancy'],
                    'capacitystatus': attributes['capacitystatus'],
                    'usagetype': attributes['usagetype'],
                    'instancesku': attributes.get('instancesku'),  # only set on unused-reservation SKUs
                    'operation': attributes['operation'],
                    'normalizationSizeFactor': attributes['normalizationSizeFactor'],
                    'ecu': attributes['ecu'],
                },
                'hardwareSpecs': {
                    'physicalProcessor': attributes['physicalProcessor'],
                    'clockSpeed': attributes.get('clockSpeed'),
                    'processorArchitecture': attributes['processorArchitecture'],
                    'vcpu': attributes['vcpu'],
                    'memory': attributes['memory'],
                    'dedicatedEbsThroughput': attributes['dedicatedEbsThroughput'],
                    'networkPerformance': attributes['networkPerformance'],
                    'gpu': attributes.get('gpu'),
                    'gpuMemory': attributes.get('gpuMemory'),
                },
                'softwareSpecs': {
                    'operatingSystem': attributes['operatingSystem'],
                    'preInstalledSw': attributes['preInstalledSw'],
                    'licenseModel': attributes['licenseModel'],
                },
                'instanceStorage': {
                    'volumeType': 'Instance Store',
                    'description': attributes['storage']
                },
                'productFeature': {
                    'intelTurboAvailable': attributes['intelTurboAvailable'],
                    'vpcnetworkingsupport': attributes['vpcnetworkingsupport'],
                    'enhancedNetworkingSupported': attributes['enhancedNetworkingSupported'],
                    'classicnetworkingsupport': attributes['classicnetworkingsupport'],
                    'intelAvx2Available': attributes['intelAvx2Available'],
                    'intelAvxAvailable': attributes['intelAvxAvailable'],
                    'processorFeatures': attributes.get('processorFeatures'),
                }
            }

            # Extract and calculate pricing information
            option_type = params.get('option', 'OnDemand')
            terms_dict = result_dict.get('terms', {}).get(option_type, {})
            if not terms_dict:
                raise PricingServiceError(f"No pricing terms found for option: {option_type}", error_code="INVALID_OPTION")
            terms = next(iter(terms_dict.values()))
            price_dimensions = terms['priceDimensions']
            price_info = next(iter(price_dimensions.values()))
            # Extract unit price and currency
            currency = next(iter(price_info['pricePerUnit']))
            value = float(price_info['pricePerUnit'].get(currency))
            
            # Calculate monthly price (730 hours)
            price_info.update({
                'unit': 'Month',
                'pricePerUnit': {
                    'currency': currency,
                    'value': value * 730
                },
                'effectiveDate': terms['effectiveDate']
            })

            product_info['listPrice'] = price_info
            return product_info

        except Exception as ex:
            logger.error(f"Failed to get instance product data: {str(ex)}")
            if isinstance(ex, boto3.exceptions.Boto3Error):
                raise PricingServiceError(str(ex), error_code=ex.__class__.__name__)
            if isinstance(ex, PricingServiceError):
                raise
            raise PricingServiceError(f"Failed to get instance product data: {str(ex)}")

    def get_product_volume(self, params: VolumeProductParams) -> ProductResponse:
        """Get EBS volume Attributes and ListPrice [unit: GB-Mo]"""
        size = validate_volume_size(params['type'], params['size'])
        try:
            # Build filters, excluding None values
            filters = [
                {'Type': 'TERM_MATCH', 'Field': 'locationType', 'Value': 'AWS Region'},
                {'Type': 'TERM_MATCH', 'Field': 'ServiceCode', 'Value': 'AmazonEC2'},
                {'Type': 'TERM_MATCH', 'Field': 'productFamily', 'Value': 'Storage'},
                {'Type': 'TERM_MATCH', 'Field': 'RegionCode', 'Value': params['region']},
                {'Type': 'TERM_MATCH', 'Field': 'volumeApiName', 'Value': params['type']}
            ]

            result = self._boto3_client.get_products(
                ServiceCode='AmazonEC2',
                Filters=filters
            )

            az = params.get('az', 'single-az')
            price_list = volume_products_for_az(result.get('PriceList', []), az)
            if not price_list and az != 'single-az':
                raise PricingServiceError(f"Multi-AZ {params['type']} isn't offered in {params['region']}", error_code="NOT_FOUND")
            if len(price_list) != 1:
                logger.warning("Invalid parameter combination for product volume")
                raise PricingServiceError('Invalid parameter combination', error_code="INVALID_PARAMS")

            result_dict = ast.literal_eval(price_list[0])
            attributes = result_dict['product']['attributes']

            # Extract and organize product information
            product_info = {
                'productMeta': {
                    'volumeType': attributes['volumeType'],
                    'location': attributes['location'],
                    'storageMedia': attributes['storageMedia'],
                    'introduceUrl': f"{VOLUME_TYPE_URL}#{params['type']}",
                    'usagetype': attributes['usagetype'],
                    'azConfiguration': az,
                },
                'productSpecs': {
                    'maxThroughputvolume': attributes['maxThroughputvolume'],
                    'maxIopsvolume': attributes.get('maxIopsvolume'),
                    'maxVolumeSize': attributes.get('maxVolumeSize'),
                    'maxIopsBurstPerformance': attributes.get('maxIopsBurstPerformance'),
                }
            }

            # Extract and calculate pricing information
            option_type = params.get('option', 'OnDemand')
            terms_dict = result_dict.get('terms', {}).get(option_type, {})
            if not terms_dict:
                raise PricingServiceError(f"No pricing terms found for option: {option_type}", error_code="INVALID_OPTION")
            terms = next(iter(terms_dict.values()))
            price_dimensions = terms['priceDimensions']
            price_info = next(iter(price_dimensions.values()))
            
            currency = next(iter(price_info['pricePerUnit']))
            value = float(price_info['pricePerUnit'].get(currency))
            
            # Calculate price for specified volume size
            price_info.update({
                'unit': 'Month',
                'pricePerUnit': {
                    'currency': currency,
                    'value': value * size
                },
                'effectiveDate': terms['effectiveDate']
            })

            product_info['listPrice'] = price_info
            return product_info

        except Exception as ex:
            logger.error(f"Failed to get volume product data: {str(ex)}")
            if isinstance(ex, boto3.exceptions.Boto3Error):
                raise PricingServiceError(str(ex), error_code=ex.__class__.__name__)
            if isinstance(ex, PricingServiceError):
                raise
            raise PricingServiceError(f"Failed to get volume product data: {str(ex)}")

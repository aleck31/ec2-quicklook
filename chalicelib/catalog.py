"""Daily snapshot of EC2 instance types per region, stored in the app's DynamoDB table."""
import gzip
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from fractions import Fraction
from typing import Any, Dict, List, Optional

import boto3
from botocore import UNSIGNED
from botocore.config import Config

from chalicelib.config import get_conf_db
from chalicelib.log import logger
from chalicelib.models import AWSServiceError, EC2ServiceError


CN_REGIONS = ('cn-north-1', 'cn-northwest-1')
CN_STS_AUDIENCE = 'sts.amazonaws.com.cn'
ITEM_PREFIX = 'instance-types#'
MEMORY_CACHE_SECONDS = 3600
# Some execution environments cannot reach China endpoints at all; fail fast there
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=30, retries={'mode': 'standard', 'max_attempts': 3})

_MEMORY_CACHE: Dict[str, tuple] = {}  # region -> (loaded_at, {instance_type: detail})


class _SharedSession:
    """One boto3 session for all sync threads: a session per thread reloads the EC2 model (~25 MB each).
    Clients are thread-safe but sessions are not, so client creation is serialized."""
    def __init__(self):
        self._session = boto3.session.Session()
        self._lock = threading.Lock()

    def client(self, *args, **kwargs):
        with self._lock:
            return self._session.client(*args, **kwargs)


def get_cn_credentials(session: _SharedSession, region: str) -> Dict[str, Any]:
    """Exchange a web identity token from this account for temporary China-region credentials"""
    try:
        role_arn = os.environ.get('CN_ROLE_ARN')
        if not role_arn:
            raise ValueError("CN_ROLE_ARN environment variable not set")

        # GetWebIdentityToken is not served by the STS global endpoint
        lab_sts = session.client('sts', region_name=os.environ.get('AWS_REGION', 'ap-southeast-1'), config=CLIENT_CONFIG)
        token = lab_sts.get_web_identity_token(
            Audience=[CN_STS_AUDIENCE], SigningAlgorithm='RS256', DurationSeconds=300
        )['WebIdentityToken']

        # Unsigned: the token is the proof, this function has no aws-cn credentials
        cn_sts = session.client('sts', region_name=region, config=CLIENT_CONFIG.merge(Config(signature_version=UNSIGNED)))
        return cn_sts.assume_role_with_web_identity(
            RoleArn=role_arn, RoleSessionName='ec2-quicklook',
            WebIdentityToken=token, DurationSeconds=3600
        )['Credentials']
    except Exception as e:
        logger.error(f"Failed to get China region credentials: {str(e)}")
        raise AWSServiceError("Failed to access China region credentials", "STS")


def _ec2_api_client(session: _SharedSession, region: str):
    if region not in CN_REGIONS:
        return session.client('ec2', region_name=region, config=CLIENT_CONFIG)
    creds = get_cn_credentials(session, region)
    return session.client(
        'ec2', region_name=region, config=CLIENT_CONFIG,
        aws_access_key_id=creds['AccessKeyId'],
        aws_secret_access_key=creds['SecretAccessKey'],
        aws_session_token=creds['SessionToken']
    )


def fetch_instance_types(session: _SharedSession, region: str) -> List[Dict[str, Any]]:
    """All instance types offered in a region, as returned by DescribeInstanceTypes"""
    ec2 = _ec2_api_client(session, region)
    return [t for page in ec2.get_paginator('describe_instance_types').paginate() for t in page['InstanceTypes']]


def save_instance_types(region: str, instance_types: List[Dict[str, Any]]) -> None:
    get_conf_db().put_item(Item={
        'name': ITEM_PREFIX + region,
        'data': gzip.compress(json.dumps(instance_types, default=str).encode()),
        'count': len(instance_types),
        'updated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    })


def list_sync_regions(session: _SharedSession) -> List[str]:
    """Regions enabled for this account, plus the China regions"""
    regions = session.client('ec2', config=CLIENT_CONFIG).describe_regions()['Regions']
    return sorted(r['RegionName'] for r in regions) + list(CN_REGIONS)


def sync_all_regions() -> Dict[str, Any]:
    """Refresh every region's snapshot; a failed region keeps its previous snapshot"""
    session = _SharedSession()

    def sync(region: str) -> str:
        try:
            types = fetch_instance_types(session, region)
            save_instance_types(region, types)
            return f'{len(types)} types'
        except Exception as e:
            logger.error(f"Instance type sync failed for {region}: {str(e)}")
            return f'failed: {type(e).__name__}'

    regions = list_sync_regions(session)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(regions, pool.map(sync, regions)))
    failed = sorted(r for r, v in results.items() if v.startswith('failed'))
    logger.info(f"Instance type sync: {len(regions) - len(failed)}/{len(regions)} regions updated, failed: {failed}")
    if failed:
        # Raising lets Lambda's async retries try again, possibly from another execution environment
        raise RuntimeError(f"Instance type sync failed for {failed}")
    return results


def load_instance_types(region: str) -> Dict[str, Dict[str, Any]]:
    """Instance types of a region from the latest snapshot, keyed by instance type"""
    cached = _MEMORY_CACHE.get(region)
    if cached and time.time() - cached[0] < MEMORY_CACHE_SECONDS:
        return cached[1]

    item = get_conf_db().get_item(Key={'name': ITEM_PREFIX + region}).get('Item')
    if not item:
        raise EC2ServiceError(f"No instance type data for region {region} yet", error_code="NOT_FOUND")
    types = json.loads(gzip.decompress(item['data'].value))
    by_type = {t['InstanceType']: t for t in types}
    _MEMORY_CACHE[region] = (time.time(), by_type)
    return by_type


# (snapshot key, device list key, kind shown to users); Inferentia appears in both Neuron and inference info, first match wins
ACCELERATOR_INFO = (
    ('GpuInfo', 'Gpus', 'GPU'), ('NeuronInfo', 'NeuronDevices', 'Accelerator'),
    ('InferenceAcceleratorInfo', 'Accelerators', 'Accelerator'), ('FpgaInfo', 'Fpgas', 'FPGA'),
    ('MediaAcceleratorInfo', 'Accelerators', 'Accelerator'),
)


def accelerator_summary(detail: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """GPU or other accelerator of an instance type, e.g. {'kind': 'GPU', 'summary': '8 × NVIDIA H100'}"""
    for info_key, list_key, kind in ACCELERATOR_INFO:
        devices = (detail.get(info_key) or {}).get(list_key) or []
        if not devices:
            continue
        parts = []
        for device in devices:
            share = device.get('GpuPartitionSize', 1)
            count = str(Fraction(share).limit_denominator(16)) if share < 1 else str(device.get('Count', 1))
            name, maker = device.get('Name', ''), device.get('Manufacturer', 'AWS')
            parts.append(f"{count} × {name if name.startswith(maker) else f'{maker} {name}'}")
        return {'kind': kind, 'summary': ', '.join(parts)}
    return None

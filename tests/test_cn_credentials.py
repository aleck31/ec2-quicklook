from datetime import datetime, timedelta, timezone

import boto3
import pytest
from botocore import UNSIGNED
from botocore.stub import Stubber

import app  # noqa: F401  # load app first, as Lambda does; chalicelib modules import each other through it
from chalicelib.product import view

CN_ROLE_ARN = 'arn:aws-cn:iam::123456789012:role/ec2-quicklook-describe'
REAL_CLIENT = boto3.client


@pytest.fixture
def sts_exchanges(monkeypatch):
    """Stub the token exchange; append (access_key, expires_in) per expected exchange."""
    monkeypatch.setenv('CN_ROLE_ARN', CN_ROLE_ARN)
    monkeypatch.setenv('AWS_REGION', 'ap-southeast-1')
    monkeypatch.setattr(view, '_EC2_CLIENT', None)
    monkeypatch.setattr(view, '_EC2_CLIENT_EXPIRATION', None)
    exchanges, stubbers = [], []

    def fake_client(service, region_name=None, config=None, **kwargs):
        client = REAL_CLIENT(service, region_name=region_name, config=config, **kwargs)
        if service != 'sts':
            return client
        stubber = Stubber(client)
        if region_name.startswith('cn-'):
            assert client.meta.config.signature_version is UNSIGNED
            access_key, expires_in = exchanges.pop(0)
            stubber.add_response('assume_role_with_web_identity', {'Credentials': {
                'AccessKeyId': access_key, 'SecretAccessKey': 'secret', 'SessionToken': 'session',
                'Expiration': datetime.now(timezone.utc) + expires_in,
            }}, {'RoleArn': CN_ROLE_ARN, 'RoleSessionName': 'ec2-quicklook', 'WebIdentityToken': 'header.payload.signature', 'DurationSeconds': 3600})
        else:
            stubber.add_response('get_web_identity_token', {'WebIdentityToken': 'header.payload.signature'},
                                 {'Audience': ['sts.amazonaws.com.cn'], 'SigningAlgorithm': 'RS256', 'DurationSeconds': 300})
        stubber.activate()
        stubbers.append(stubber)
        return client

    monkeypatch.setattr(view.boto3, 'client', fake_client)
    yield exchanges
    assert not exchanges, 'expected exchange did not happen'
    for stubber in stubbers:
        stubber.assert_no_pending_responses()


def access_key_of(ec2_client):
    return ec2_client._boto3_client._request_signer._credentials.access_key


def test_cn_client_uses_exchanged_credentials_and_caches_them(sts_exchanges):
    sts_exchanges.append(('ASIAFIRSTEXAMPLE0001', timedelta(hours=1)))
    client = view.get_ec2_client('cn-north-1')
    assert client.region == 'cn-north-1'
    assert access_key_of(client) == 'ASIAFIRSTEXAMPLE0001'
    assert view.get_ec2_client('cn-north-1') is client


def test_cn_client_rebuilt_before_credentials_expire(sts_exchanges):
    sts_exchanges.extend([('ASIAFIRSTEXAMPLE0001', timedelta(minutes=4)), ('ASIASECONDEXAMPLE001', timedelta(hours=1))])
    view.get_ec2_client('cn-northwest-1')
    assert access_key_of(view.get_ec2_client('cn-northwest-1')) == 'ASIASECONDEXAMPLE001'

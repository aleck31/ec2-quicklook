import boto3
from botocore import UNSIGNED
from botocore.stub import Stubber

from chalicelib import catalog

CN_ROLE_ARN = 'arn:aws-cn:iam::123456789012:role/ec2-quicklook-describe'
TOKEN = 'header.payload.signature'


class StubbedSession:
    """Real clients, with both STS calls of the token exchange stubbed."""
    def __init__(self):
        self._session = boto3.session.Session()
        self.stubbers = []

    def client(self, service, region_name=None, config=None, **kwargs):
        client = self._session.client(service, region_name=region_name, config=config, **kwargs)
        if service != 'sts':
            return client
        stubber = Stubber(client)
        if region_name.startswith('cn-'):
            assert client.meta.config.signature_version is UNSIGNED
            stubber.add_response('assume_role_with_web_identity', {'Credentials': {
                'AccessKeyId': 'ASIAEXAMPLEEXAMPLE01', 'SecretAccessKey': 'secret', 'SessionToken': 'session',
                'Expiration': '2030-01-01T00:00:00Z',
            }}, {'RoleArn': CN_ROLE_ARN, 'RoleSessionName': 'ec2-quicklook', 'WebIdentityToken': TOKEN, 'DurationSeconds': 3600})
        else:
            stubber.add_response('get_web_identity_token', {'WebIdentityToken': TOKEN},
                                 {'Audience': ['sts.amazonaws.com.cn'], 'SigningAlgorithm': 'RS256', 'DurationSeconds': 300})
        stubber.activate()
        self.stubbers.append(stubber)
        return client


def test_cn_ec2_client_uses_exchanged_credentials(monkeypatch):
    monkeypatch.setenv('CN_ROLE_ARN', CN_ROLE_ARN)
    monkeypatch.setenv('AWS_REGION', 'ap-southeast-1')
    session = StubbedSession()

    ec2 = catalog._ec2_api_client(session, 'cn-north-1')

    assert ec2.meta.region_name == 'cn-north-1'
    assert ec2._request_signer._credentials.access_key == 'ASIAEXAMPLEEXAMPLE01'
    assert len(session.stubbers) == 2
    for stubber in session.stubbers:
        stubber.assert_no_pending_responses()

from types import SimpleNamespace

import pytest

from chalicelib import sdk
from chalicelib.product import view


@pytest.fixture
def regional_catalog(monkeypatch):
    categories = [{
        'category': 'general',
        'family': [
            {'name': 'm6i', 'note': 'Intel', 'architecture': 'x86_64'},
            {'name': 'm7i', 'note': 'Intel', 'architecture': 'x86_64'},
            {'name': 'm7g', 'note': 'ARM', 'architecture': 'x86_64'},
        ],
    }]
    snapshots = {
        'us-east-1': {
            'm7i.large': {'CurrentGeneration': True, 'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'}},
            'm7g.large': {'CurrentGeneration': True, 'ProcessorInfo': {'SupportedArchitectures': ['arm64'], 'Manufacturer': 'AWS'}},
        },
        'cn-north-1': {
            'm6i.large': {'CurrentGeneration': False, 'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'}},
        },
        'empty-region': {},
    }
    monkeypatch.setattr(sdk, 'load_config', lambda name: categories)
    monkeypatch.setattr(sdk, 'load_instance_types', snapshots.__getitem__)
    return snapshots


@pytest.mark.parametrize(('region', 'architecture', 'expected'), [
    ('us-east-1', None, ['m7g', 'm7i']),
    ('us-east-1', 'x86_64', ['m7i']),
    ('us-east-1', 'arm64', ['m7g']),
    ('cn-north-1', None, ['m6i']),
    ('empty-region', None, []),
])
def test_families_require_a_regional_size(regional_catalog, region, architecture, expected):
    assert [family['name'] for family in sdk.EC2Client(region).list_instance_family(architecture)] == expected


def test_family_architecture_and_vendor_come_from_snapshot(regional_catalog):
    assert sdk.EC2Client('us-east-1').list_instance_family('arm64') == [{
        'category': 'general', 'name': 'm7g', 'note': 'ARM', 'architecture': 'arm64', 'vendor': 'AWS',
        'currentGeneration': True, 'retired': False,
    }]


def test_family_returns_first_supported_architecture(regional_catalog):
    regional_catalog['us-east-1']['m7i.large']['ProcessorInfo']['SupportedArchitectures'] = ['x86_64', 'i386']

    family = sdk.EC2Client('us-east-1').list_instance_family('i386')[0]

    assert family['name'] == 'm7i'
    assert family['architecture'] == 'x86_64'


def test_unknown_snapshot_family_is_included_as_other(regional_catalog):
    regional_catalog['us-east-1']['m8i.large'] = {
        'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'},
    }

    family = next(family for family in sdk.EC2Client('us-east-1').list_instance_family() if family['name'] == 'm8i')

    assert family == {
        'category': 'other', 'name': 'm8i', 'note': '', 'architecture': 'x86_64', 'vendor': 'Intel',
        'currentGeneration': False, 'retired': False,
    }


@pytest.mark.parametrize('retired', [False, True])
def test_family_flags_use_regional_snapshot_and_config_without_filtering(regional_catalog, retired):
    sdk.load_config('instance')[0]['family'][0]['retired'] = retired
    regional_catalog['us-east-1']['m6i.large'] = {
        'CurrentGeneration': True, 'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'},
    }

    us_family = next(family for family in sdk.EC2Client('us-east-1').list_instance_family() if family['name'] == 'm6i')
    cn_family = sdk.EC2Client('cn-north-1').list_instance_family()[0]

    assert us_family['currentGeneration'] is True
    assert cn_family['currentGeneration'] is False
    assert us_family['retired'] is retired
    assert cn_family['retired'] is retired


def test_apple_and_mac_families_are_excluded(regional_catalog):
    regional_catalog['us-east-1'].update({
        'mac2.metal': {'ProcessorInfo': {'SupportedArchitectures': ['arm64'], 'Manufacturer': 'Apple'}},
        'mac1.metal': {'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'}},
        'apple.large': {'ProcessorInfo': {'SupportedArchitectures': ['arm64'], 'Manufacturer': 'Apple'}},
    })

    assert [family['name'] for family in sdk.EC2Client('us-east-1').list_instance_family()] == ['m7g', 'm7i']


def test_family_list_tracks_snapshot_refresh(regional_catalog):
    client = sdk.EC2Client('us-east-1')
    assert [family['name'] for family in client.list_instance_family('x86_64')] == ['m7i']

    regional_catalog['us-east-1'] = {
        'm6i.large': {'CurrentGeneration': False, 'ProcessorInfo': {'SupportedArchitectures': ['x86_64'], 'Manufacturer': 'Intel'}},
    }

    assert [family['name'] for family in client.list_instance_family('x86_64')] == ['m6i']


@pytest.mark.parametrize(('filters', 'expected'), [
    ({}, ['m7g', 'm7i']),
    ({'arch': 'arm64'}, ['m7g']),
    ({'category': 'general'}, ['m7g', 'm7i']),
    ({'category': 'other'}, []),
])
def test_family_endpoint_accepts_optional_architecture_and_category(monkeypatch, regional_catalog, filters, expected):
    monkeypatch.setattr(view, 'bp', SimpleNamespace(current_request=SimpleNamespace(query_params={'region': 'us-east-1', **filters})))
    monkeypatch.setattr(view, 'get_ec2_client', sdk.EC2Client)

    response = view.get_param_list('family')

    assert response.status_code == 200
    assert [family['name'] for family in response.body] == expected

import pytest

from chalicelib import sdk


@pytest.mark.parametrize('volume_type, size, ok', [
    ('gp3', '65536', True), ('gp3', '65537', False), ('io1', '3', False),
    ('st1', '125', True), ('standard', '1025', False), ('gp3', '1.5', False),
])
def test_volume_size_follows_type_limits(volume_type, size, ok):
    if ok:
        assert sdk.validate_volume_size(volume_type, size) == int(size)
    else:
        with pytest.raises(sdk.PricingServiceError) as err:
            sdk.validate_volume_size(volume_type, size)
        assert err.value.error_code == 'INVALID_PARAMS'

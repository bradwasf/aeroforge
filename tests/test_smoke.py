import aeroforge


def test_core_extension_loads():
    assert aeroforge.core_version() == aeroforge.__version__

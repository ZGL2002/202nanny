def test_package_importable():
    import nanny
    from nanny.errors import NannyError

    assert issubclass(NannyError, Exception)

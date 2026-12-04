import warnings


def test_the_old_name_still_works():
    with warnings.catch_warnings(record=True):
        warnings.simplefilter("always")
        import seoul_signal_clock
        from seoul_signal_clock.taps import TapLearner
    import seoul_crosswalk_signal
    from seoul_crosswalk_signal.taps import TapLearner as New
    assert TapLearner is New and seoul_signal_clock.__version__ == seoul_crosswalk_signal.__version__

import garmin_sync


def test_none_if_negative():
    assert garmin_sync._none_if_negative(None) is None
    assert garmin_sync._none_if_negative(-1) is None
    assert garmin_sync._none_if_negative(0) == 0
    assert garmin_sync._none_if_negative(42) == 42


def test_extract_activity_row():
    activity = {
        "activityId": 123,
        "startTimeLocal": "2026-03-01 07:30:00",
        "activityType": {"typeKey": "running"},
        "duration": 1800.0,
        "aerobicTrainingEffect": 3.2,
        "anaerobicTrainingEffect": 0.4,
    }
    assert garmin_sync._extract_activity_row(activity) == (123, "2026-03-01", "running", 30.0, 3.2, 0.4)


def test_extract_activity_row_tolerates_missing_fields():
    assert garmin_sync._extract_activity_row({"activityId": 1}) == (1, None, None, None, None, None)


def test_readiness_fields():
    data = [
        {
            "score": 62,
            "acuteLoad": 410,
            "level": "MODERATE",
            "feedbackShort": "GOOD_SLEEP_HISTORY",
            "recoveryTime": 600,
        }
    ]
    score, load, summary = garmin_sync._extract_readiness_fields(data)
    assert (score, load) == (62, 410)
    assert summary == "MODERATE readiness (62/100) -- Good Sleep History, 10.0h recovery remaining"


def test_readiness_fields_without_data():
    assert garmin_sync._extract_readiness_fields([]) == (None, None, None)
    assert garmin_sync._extract_readiness_fields(None) == (None, None, None)

"""Object storage (M3 S5): a folder in development, R2 in production, one interface."""

from unittest.mock import MagicMock

import pytest

from app.storage import InvalidKey, LocalStorage, R2Storage


def test_local_storage_round_trip(tmp_path):
    store = LocalStorage(tmp_path)
    store.put("ml/models/x/1/model.pt", b"weights")
    assert (
        store.exists("ml/models/x/1/model.pt") and store.get("ml/models/x/1/model.pt") == b"weights"
    )
    store.delete("ml/models/x/1/model.pt")
    store.delete("ml/models/x/1/model.pt")  # deleting twice is fine
    assert not store.exists("ml/models/x/1/model.pt")


@pytest.mark.parametrize("key", ["", "/etc/passwd", "../outside", "u/1/../../escape"])
def test_a_key_can_never_leave_its_root(tmp_path, key):
    with pytest.raises(InvalidKey):
        LocalStorage(tmp_path).put(key, b"x")


def test_r2_storage_speaks_the_s3_api():
    client = MagicMock()
    client.get_object.return_value = {"Body": MagicMock(read=lambda: b"data")}
    store = R2Storage(client, "carefity-private")
    store.put("u/1/a.jpg", b"jpeg", "image/jpeg")
    client.put_object.assert_called_once_with(
        Bucket="carefity-private", Key="u/1/a.jpg", Body=b"jpeg", ContentType="image/jpeg"
    )
    assert store.get("u/1/a.jpg") == b"data"
    store.delete("u/1/a.jpg")
    client.delete_object.assert_called_once_with(Bucket="carefity-private", Key="u/1/a.jpg")
    missing = Exception()
    missing.response = {"Error": {"Code": "404"}}  # type: ignore[attr-defined]
    client.head_object.side_effect = missing
    assert store.exists("u/1/a.jpg") is False

import json
import stat

from buildview.auth import SERVICE_NAME, CredentialStore, Credentials, StorageBackend


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, account):
        return self.store.get((service, account))

    def set_password(self, service, account, password):
        self.store[(service, account)] = password

    def delete_password(self, service, account):
        del self.store[(service, account)]


class BrokenKeyring:
    """Simulates a headless/SSH-only environment with no Secret Service
    provider for keyring to talk to."""

    def get_password(self, service, account):
        raise RuntimeError("No recommended backend was available.")

    def set_password(self, service, account, password):
        raise RuntimeError("No recommended backend was available.")

    def delete_password(self, service, account):
        raise RuntimeError("No recommended backend was available.")


def make_store(tmp_path, keyring_backend=None):
    return CredentialStore(
        path=tmp_path / "config.json", keyring_backend=keyring_backend or FakeKeyring()
    )


def test_load_returns_none_when_no_config_file(tmp_path):
    store = make_store(tmp_path)
    assert store.load() is None


def test_save_then_load_round_trips_credentials(tmp_path):
    store = make_store(tmp_path)
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")

    backend = store.save(creds)
    loaded = store.load()

    assert backend is StorageBackend.KEYRING
    assert loaded == creds


def test_save_falls_back_to_file_when_keyring_unavailable(tmp_path):
    store = make_store(tmp_path, keyring_backend=BrokenKeyring())
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")

    backend = store.save(creds)

    assert backend is StorageBackend.FALLBACK_FILE
    assert store.token_fallback_path.read_text() == "secret"


def test_fallback_token_file_is_only_readable_by_owner(tmp_path):
    store = make_store(tmp_path, keyring_backend=BrokenKeyring())
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")

    store.save(creds)

    mode = stat.S_IMODE(store.token_fallback_path.stat().st_mode)
    assert mode == stat.S_IRUSR | stat.S_IWUSR


def test_load_reads_token_from_fallback_file(tmp_path):
    store = make_store(tmp_path, keyring_backend=BrokenKeyring())
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")
    store.save(creds)

    loaded = store.load()

    assert loaded == creds


def test_config_file_does_not_contain_token(tmp_path):
    store = make_store(tmp_path)
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")

    store.save(creds)

    data = json.loads(store.path.read_text())
    assert "token" not in data
    assert "secret" not in store.path.read_text()


def test_load_returns_none_when_token_missing_from_keyring(tmp_path):
    store = make_store(tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"server": "https://jenkins.example.com", "username": "alice"}))

    assert store.load() is None


def test_clear_removes_config_and_token(tmp_path):
    store = make_store(tmp_path)
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")
    store.save(creds)

    store.clear()

    assert not store.path.exists()
    assert store.load() is None


def test_clear_removes_fallback_token_file(tmp_path):
    store = make_store(tmp_path, keyring_backend=BrokenKeyring())
    creds = Credentials(server="https://jenkins.example.com", username="alice", token="secret")
    store.save(creds)

    store.clear()

    assert not store.token_fallback_path.exists()
    assert store.load() is None


def test_save_then_load_round_trips_server_type(tmp_path):
    store = make_store(tmp_path)
    creds = Credentials(
        server="https://awx.example.com", username="alice", token="secret", server_type="awx"
    )

    store.save(creds)
    loaded = store.load()

    assert loaded == creds
    assert loaded.server_type == "awx"
    assert json.loads(store.path.read_text())["server_type"] == "awx"


def test_load_defaults_server_type_to_jenkins_for_pre_refactor_config(tmp_path):
    store = make_store(tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"server": "https://jenkins.example.com", "username": "alice"}))
    store._keyring.set_password(SERVICE_NAME, "https://jenkins.example.com|alice", "secret")

    loaded = store.load()

    assert loaded is not None
    assert loaded.server_type == "jenkins"

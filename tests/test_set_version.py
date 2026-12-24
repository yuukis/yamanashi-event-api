import pytest
import yaml

from scripts.set_version import CONFIG_PATH, set_version

CONFIG = """# A comment
metadata:
  title: 'Test'

  # Shown in the API document
  version: '1.9.1' # current

other:
  version: '5.0.0'
"""


# 1.10.0 is higher than 1.9.1 only when compared as numbers. The current
# version is accepted, for a release whose version is already in the file.
@pytest.mark.parametrize("version", ["1.9.1", "1.9.2", "1.10.0", "2.0.0"])
def test_only_the_version_changes(version):
    assert set_version(CONFIG, version) == CONFIG.replace("1.9.1", version)


@pytest.mark.parametrize("version", [
    "", "1.10", "v1.10.0", "1.10.0-rc1", "1.010.0", "1.10.0\n", "1.10.0'"])
def test_malformed_version_is_rejected(version):
    with pytest.raises(ValueError, match="X.Y.Z"):
        set_version(CONFIG, version)


@pytest.mark.parametrize("version", ["1.9.0", "1.8.11", "0.10.0"])
def test_lower_version_is_rejected(version):
    with pytest.raises(ValueError, match="lower"):
        set_version(CONFIG, version)


def test_version_of_another_section_is_not_used():
    with pytest.raises(ValueError, match="not found"):
        set_version("metadata:\n  title: 'a'\nother:\n  version: '1.0.0'\n",
                    "1.1.0")


def test_real_config():
    text = CONFIG_PATH.read_text(encoding="utf-8")
    expected = yaml.safe_load(text)
    expected["metadata"]["version"] = "999.0.0"
    assert yaml.safe_load(set_version(text, "999.0.0")) == expected

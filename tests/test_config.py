import bac2bac_kicad.config as config_module
from bac2bac_kicad.config import load_config, save_stock_path

EXAMPLE = (
    "; comment\r\n[inventaire]\r\n; Path of bacs.csv\r\nchemin = bacs.csv\r\n"
    "bacs_par_tiroir = 30\r\n\r\n[farnell]\r\ncle_api = SECRET\r\n"
)


def test_replaces_the_path_and_keeps_the_rest(tmp_path):
    ini = tmp_path / "config.ini"
    ini.write_bytes(EXAMPLE.encode("utf-8"))
    other = tmp_path / "elsewhere" / "stock.csv"
    other.parent.mkdir()
    other.write_text("bac\n")
    save_stock_path(other, ini)
    text = ini.read_bytes().decode("utf-8")
    assert "chemin = elsewhere/stock.csv\r\n" in text
    assert text.count("chemin =") == 1
    assert "; Path of bacs.csv" in text and "cle_api = SECRET" in text
    config = load_config(ini)
    assert config.stock_path.resolve() == other.resolve()
    assert config.bins_per_drawer == 30


def test_path_outside_the_folder_is_absolute(tmp_path):
    ini = tmp_path / "plugin" / "config.ini"
    ini.parent.mkdir()
    ini.write_text("[inventaire]\nbacs_par_tiroir = 42\n", encoding="utf-8")
    other = tmp_path / "stock.csv"
    save_stock_path(other, ini)
    assert load_config(ini).stock_path == other.resolve()
    assert ini.read_text(encoding="utf-8").startswith("[inventaire]\npath = ")


def test_english_and_french_names_give_the_same_config(tmp_path):
    english = tmp_path / "english.ini"
    english.write_text(
        "[stock]\npath = s.csv\nbins_per_drawer = 30\n[bom]\nboard_count = 4\noutput_folder = out\n"
        "[farnell]\napi_key = K%1\nstore = uk.farnell.com\n[parts]\nexcluded = TP, MH\noutside = J, K\n"
        "[ibom]\npath = i.py\npython = p.exe\n", encoding="utf-8")
    french = tmp_path / "french.ini"
    french.write_text(
        "[inventaire]\nchemin = s.csv\nbacs_par_tiroir = 30\n[bom]\nnombre_cartes = 4\ndossier_sortie = out\n"
        "[farnell]\ncle_api = K%1\nmagasin = uk.farnell.com\n[composants]\nexclus = TP, MH\nhors_servante = J, K\n"
        "[ibom]\nchemin = i.py\npython = p.exe\n", encoding="utf-8")
    config = load_config(english)
    assert config == load_config(french)
    assert (config.stock_path, config.bins_per_drawer, config.board_count) == (tmp_path / "s.csv", 30, 4)
    assert (config.farnell_api_key, config.outside_prefixes) == ("K%1", ("J", "K"))


def test_the_example_gives_the_default_config():
    config = load_config(config_module.PLUGIN_FOLDER / "config.example.ini")
    assert config == config_module.Config(config_module.PLUGIN_FOLDER / "bacs.csv")


def test_creates_config_from_the_example(tmp_path):
    (tmp_path / "config.example.ini").write_text("[bom]\nnombre_cartes = 3\n", encoding="utf-8")
    ini = tmp_path / "config.ini"
    save_stock_path(tmp_path / "x.csv", ini)
    config = load_config(ini)
    assert config.stock_path.name == "x.csv" and config.board_count == 3
    assert (tmp_path / "config.example.ini").read_text(encoding="utf-8") == "[bom]\nnombre_cartes = 3\n"


# --- User folder (%APPDATA%\bac2bac_kicad) ---------------------------------------------


def _installation(tmp_path, monkeypatch, old=False):
    """Plugin (with its example) and empty user folder, isolated in tmp_path."""
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "config.example.ini").write_text("[inventaire]\nchemin = bacs.csv\n", encoding="utf-8")
    if old:
        (plugin / "config.ini").write_text("[bom]\nnombre_cartes = 5\n", encoding="utf-8")
    user_file = tmp_path / "appdata" / "bac2bac_kicad"
    monkeypatch.setattr(config_module, "PLUGIN_FOLDER", plugin)
    monkeypatch.setenv("BAC2BAC_KICAD_DIR", str(user_file))
    return plugin, user_file


def test_without_config_paths_are_in_the_user_folder(tmp_path, monkeypatch):
    plugin, user_file = _installation(tmp_path, monkeypatch)
    config = load_config()
    # relative bacs.csv: with the user's data, not in the plugin
    assert config.stock_path == user_file / "bacs.csv"
    assert config_module.farnell_cache_path() == user_file / "farnell_cache.json"
    assert not user_file.exists()  # reading creates nothing


def test_choosing_the_stock_creates_the_user_config(tmp_path, monkeypatch):
    plugin, user_file = _installation(tmp_path, monkeypatch)
    csv = tmp_path / "shared" / "bacs.csv"
    file = save_stock_path(csv)
    assert file == user_file / "config.ini"
    assert not (plugin / "config.ini").exists()
    assert load_config().stock_path == csv.resolve()


def test_old_config_of_the_plugin_folder_is_still_read(tmp_path, monkeypatch):
    plugin, user_file = _installation(tmp_path, monkeypatch, old=True)
    assert config_module.config_file() == plugin / "config.ini"
    assert load_config().board_count == 5
    assert config_module.farnell_cache_path() == plugin / "farnell_cache.json"
    # once there is a user config.ini, it comes first
    user_file.mkdir(parents=True)
    (user_file / "config.ini").write_text("[bom]\nnombre_cartes = 2\n", encoding="utf-8")
    assert load_config().board_count == 2


def test_environment_variables_in_the_path(tmp_path, monkeypatch):
    monkeypatch.setenv("BAC2BAC_TEST", str(tmp_path / "x"))
    ini = tmp_path / "config.ini"
    ini.write_text("[inventaire]\nchemin = %BAC2BAC_TEST%/bacs.csv\n", encoding="utf-8")
    if config_module.os.name == "nt":
        assert load_config(ini).stock_path == tmp_path / "x" / "bacs.csv"
    else:
        load_config(ini)  # no interpolation error from configparser


def test_settings_of_version_1_0_are_still_used(tmp_path, monkeypatch):
    _, user = _installation(tmp_path, monkeypatch, old=True)
    old = user.with_name("servante_ibom")
    old.mkdir(parents=True)
    (old / "config.ini").write_text("[bom]\nnombre_cartes = 7\n", encoding="utf-8")
    config = load_config()
    assert config.board_count == 7
    assert config.stock_path == old / "bacs.csv"  # relative path: next to the old config.ini
    assert config_module.farnell_cache_path() == old / "farnell_cache.json"

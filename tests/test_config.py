from pathlib import Path

from bac2bac_kicad.config import charger_config, enregistrer_chemin_inventaire

EXEMPLE = (
    "; commentaire\r\n[inventaire]\r\n; Chemin vers bacs.csv\r\nchemin = bacs.csv\r\n"
    "bacs_par_tiroir = 30\r\n\r\n[farnell]\r\ncle_api = SECRET\r\n"
)


def test_remplace_chemin_et_conserve_le_reste(tmp_path):
    ini = tmp_path / "config.ini"
    ini.write_bytes(EXEMPLE.encode("utf-8"))
    autre = tmp_path / "ailleurs" / "stock.csv"
    autre.parent.mkdir()
    autre.write_text("bac\n")
    enregistrer_chemin_inventaire(autre, ini)
    texte = ini.read_bytes().decode("utf-8")
    assert "chemin = ailleurs/stock.csv\r\n" in texte
    assert texte.count("chemin =") == 1
    assert "; Chemin vers bacs.csv" in texte and "cle_api = SECRET" in texte
    config = charger_config(ini)
    assert config.chemin_inventaire.resolve() == autre.resolve()
    assert config.bacs_par_tiroir == 30


def test_chemin_hors_dossier_absolu(tmp_path):
    ini = tmp_path / "plugin" / "config.ini"
    ini.parent.mkdir()
    ini.write_text("[inventaire]\nbacs_par_tiroir = 42\n", encoding="utf-8")
    autre = tmp_path / "stock.csv"
    enregistrer_chemin_inventaire(autre, ini)
    assert charger_config(ini).chemin_inventaire == autre.resolve()
    assert ini.read_text(encoding="utf-8").startswith("[inventaire]\nchemin = ")


def test_cree_config_depuis_exemple(tmp_path):
    (tmp_path / "config.example.ini").write_text("[bom]\nnombre_cartes = 3\n", encoding="utf-8")
    ini = tmp_path / "config.ini"
    enregistrer_chemin_inventaire(tmp_path / "x.csv", ini)
    config = charger_config(ini)
    assert config.chemin_inventaire.name == "x.csv" and config.nombre_cartes == 3
    assert (tmp_path / "config.example.ini").read_text(encoding="utf-8") == "[bom]\nnombre_cartes = 3\n"


# --- Dossier utilisateur (%APPDATA%\bac2bac_kicad) -------------------------------------

import bac2bac_kicad.config as module_config


def _installation(tmp_path, monkeypatch, ancien=False):
    """Plugin (avec son exemple) et dossier utilisateur vide, isolés dans tmp_path."""
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "config.example.ini").write_text("[inventaire]\nchemin = bacs.csv\n", encoding="utf-8")
    if ancien:
        (plugin / "config.ini").write_text("[bom]\nnombre_cartes = 5\n", encoding="utf-8")
    utilisateur = tmp_path / "appdata" / "bac2bac_kicad"
    monkeypatch.setattr(module_config, "DOSSIER_PLUGIN", plugin)
    monkeypatch.setenv("BAC2BAC_KICAD_DIR", str(utilisateur))
    return plugin, utilisateur


def test_sans_config_chemins_dans_dossier_utilisateur(tmp_path, monkeypatch):
    plugin, utilisateur = _installation(tmp_path, monkeypatch)
    config = charger_config()
    # bacs.csv relatif : rangé avec les données de l'utilisateur, pas dans le plugin
    assert config.chemin_inventaire == utilisateur / "bacs.csv"
    assert module_config.chemin_cache_farnell() == utilisateur / "farnell_cache.json"
    assert not utilisateur.exists()  # la lecture ne crée rien


def test_choisir_inventaire_cree_config_utilisateur(tmp_path, monkeypatch):
    plugin, utilisateur = _installation(tmp_path, monkeypatch)
    csv = tmp_path / "partage" / "bacs.csv"
    fichier = enregistrer_chemin_inventaire(csv)
    assert fichier == utilisateur / "config.ini"
    assert not (plugin / "config.ini").exists()
    assert charger_config().chemin_inventaire == csv.resolve()


def test_ancien_config_du_plugin_reste_lu(tmp_path, monkeypatch):
    plugin, utilisateur = _installation(tmp_path, monkeypatch, ancien=True)
    assert module_config.fichier_config() == plugin / "config.ini"
    assert charger_config().nombre_cartes == 5
    assert module_config.chemin_cache_farnell() == plugin / "farnell_cache.json"
    # dès qu'un config.ini utilisateur existe, il est prioritaire
    utilisateur.mkdir(parents=True)
    (utilisateur / "config.ini").write_text("[bom]\nnombre_cartes = 2\n", encoding="utf-8")
    assert charger_config().nombre_cartes == 2


def test_variables_environnement_dans_le_chemin(tmp_path, monkeypatch):
    monkeypatch.setenv("SERVANTE_TEST", str(tmp_path / "x"))
    ini = tmp_path / "config.ini"
    ini.write_text("[inventaire]\nchemin = %SERVANTE_TEST%/bacs.csv\n", encoding="utf-8")
    if module_config.os.name == "nt":
        assert charger_config(ini).chemin_inventaire == tmp_path / "x" / "bacs.csv"
    else:
        charger_config(ini)  # pas d'erreur d'interpolation de configparser


def test_settings_of_version_1_0_are_still_used(tmp_path, monkeypatch):
    _, user = _installation(tmp_path, monkeypatch, ancien=True)
    old = user.with_name("servante_ibom")
    old.mkdir(parents=True)
    (old / "config.ini").write_text("[bom]\nnombre_cartes = 7\n", encoding="utf-8")
    config = charger_config()
    assert config.nombre_cartes == 7
    assert config.chemin_inventaire == old / "bacs.csv"  # relative path: next to the old config.ini
    assert module_config.chemin_cache_farnell() == old / "farnell_cache.json"

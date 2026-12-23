"""Translation catalog and per-user language preference."""

import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

DEFAULT_LANGUAGE = "en"
CATALOG_DIR = Path(__file__).with_name("locales")


class Localization:
    def __init__(self):
        self.catalogs = {
            path.stem: json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(CATALOG_DIR.glob("*.json"))
        }
        self.languages = {code: catalog["language_name"] for code, catalog in self.catalogs.items()}
        config = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config")
        if not config.is_absolute():
            config = Path.home() / ".config"
        self.path = config / "pcmonitoringlinux" / "settings.json"
        self.settings = self.read_settings()
        saved = self.settings.get("language")
        self.language = saved if isinstance(saved, str) and saved in self.languages else self.system_language()

    def read_settings(self):
        try:
            settings = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return settings if isinstance(settings, dict) else {}

    def system_language(self):
        for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
            value = os.environ.get(variable)
            if value:
                for locale in value.split(":"):
                    code = locale.replace("-", "_").split(".")[0].split("@")[0].split("_")[0].lower()
                    if code in self.languages:
                        return code
                return DEFAULT_LANGUAGE
        return DEFAULT_LANGUAGE

    def text(self, key, **values):
        value = self.catalogs[self.language].get(key, self.catalogs[DEFAULT_LANGUAGE].get(key, key))
        return value.format(**values) if values else value

    def choose(self, language):
        if language not in self.languages:
            return False
        self.language = language
        self.settings["language"] = language
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(self.settings, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            temporary.replace(self.path)
        except OSError as error:
            logging.warning("%s: %s", self.text("settings_error"), error)
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            return False
        return True

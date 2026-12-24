import datetime
import glob
import logging
import os
from trading_core.file_manager import FileManager
from trading_core.config_manager import ConfigManager
from trading_utils import config_utils
from trading_utils import ruamel_confg_util
from typing import Dict
import time
import datetime
import logging


logger = logging.getLogger(__name__)

class RuntimeManager:
    """
    Handles:
      - config reload
      - saving application state
      - generating unique run numbers
      - attaching runtime metadata
    Reusable for ALL engines.
    """
    _last_update_times: Dict[str, float] = {}
    _runtime_flags: Dict[str, bool] = {}

    DEFAULT_INTERVAL = 60.0  # seconds

    def __init__(self, boot):
        self.boot = boot
        self.portfolio_id = boot.portfolio_id
        self.app_config = boot.app_config
        self.application_state = boot.application_state
        # Modification times of all config files seen at the last load (kept in memory only).
        # None at startup, so the first reload_config() always loads from disk.
        self._config_signature = None

    @classmethod
    def is_due(
            cls,
            key: str,
            interval_sec: float | None = None,
            skip_first: bool = False,
            min_time_hhmm: int | None = None,  # e.g. 930
    ) -> bool:
        now = time.time()
        interval_sec = interval_sec or cls.DEFAULT_INTERVAL

        # -------------------------------------------------
        # Time-of-day gate (HHMM as int, e.g. 930, 1600)
        # -------------------------------------------------
        if min_time_hhmm is not None:
            now_hhmm = int(datetime.datetime.now().strftime("%H%M"))

            if now_hhmm < min_time_hhmm:
                logger.debug(
                    f"[RuntimeManager] {key} blocked by time gate: "
                    f"{now_hhmm} < {min_time_hhmm}"
                )
                return False

        last = cls._last_update_times.get(key)

        # -------------------------------------------------
        # First time ever
        # -------------------------------------------------
        if last is None:
            cls._last_update_times[key] = now
            if skip_first:
                logger.debug(f"[RuntimeManager] {key} first call skipped")
                return False
            return True

        # -------------------------------------------------
        # Normal timing logic
        # -------------------------------------------------
        if now - last >= interval_sec:
            logger.info(f"[RuntimeManager] {key} is due, now-last: {now - last}")
            cls._last_update_times[key] = now
            return True

        return False

    @classmethod
    def should_run_once(cls, key: str, min_time_hhmm: int | None = None) -> bool:
        """
        Returns True only once per runtime.
        Subsequent calls return False.
        """
        if min_time_hhmm is not None:
            now_hhmm = int(datetime.datetime.now().strftime("%H%M"))

            if now_hhmm < min_time_hhmm:
                logger.debug(
                    f"[RuntimeManager] {key} blocked by time gate: "
                    f"{now_hhmm} < {min_time_hhmm}"
                )
                return False

        if cls._runtime_flags.get(key):
            return False

        cls._runtime_flags[key] = True
        logger.debug(f"[RuntimeManager] run-once executed: {key}")
        return True

    # -------------------------------------------------------
    # CONFIG HANDLING
    # -------------------------------------------------------
    def reload_config(self):
        """Reload config for this portfolio_id, only if a config file changed since the last load."""
        # Signature = (path, modification time) of every yaml in the configs folder
        # (includes the .local.yaml files and the runtime file written by the UI).
        signature = tuple(sorted((f, os.path.getmtime(f)) for f in glob.glob('../configs/*.yaml')))
        if signature == self._config_signature:
            return self.app_config  # nothing changed, skip parsing the yaml files (~0.5 s)
        self._config_signature = signature

        logger.info(f"[reload_config] Reloading config for portfolio {self.portfolio_id}")
        load_started_at = time.perf_counter()
        self.app_config = ConfigManager.load(self.portfolio_id)
        logger.info(
            f"[reload_config] Config load completed for portfolio {self.portfolio_id} "
            f"in {time.perf_counter() - load_started_at:.3f}s"
        )
        logger.info(f"[reload_config] Config reloaded for portfolio {self.portfolio_id}")
        self.boot.app_config = self.app_config
        logger.info(f"[reload_config] boot.app_config updated for portfolio {self.portfolio_id}")
        logger.debug(f"[reload_config] Config: {self.app_config}")
        return self.app_config


    # -------------------------------------------------------
    # RUN NUMBER / METADATA
    # -------------------------------------------------------
    def generate_unique_run_number(self, run_number: int) -> str:
        now = datetime.datetime.now()
        unique = f"{now:%Y%m%d-%H%M%S}-{run_number}"
        self.application_state['unique_run_number'] = unique
        return unique

    # -------------------------------------------------------
    # RUNTIME CONTROL (EXIT, PAUSE, ETC.)
    # -------------------------------------------------------
    def reload_runtime_config(self):
        """
        Load runtime control flags (exit, pause, etc)
        and project them into application_state.
        """
        try:
            runtime_cfg = config_utils.load_runtime_config(self.application_state.get("portfolio_id"))
        except FileNotFoundError:
            runtime_cfg = {}

        if runtime_cfg.get('exit', False) == True:
            ruamel_confg_util.update_runtime_config_and_save(self.application_state.get('portfolio_id'),'exit', False)
            engine_state = self.application_state.setdefault("engine", {})

            engine_state["exit_requested"] = True
            engine_state["exit_requested_at"] = self.now_Y_M_D_H_S()

        return runtime_cfg

    # -------------------------------------------------------
    # HELPERS
    # -------------------------------------------------------
    @staticmethod
    def now_hhmm():
        return int(datetime.datetime.now().strftime("%H%M"))

    @staticmethod
    def now_hh_mm_ss():
        return datetime.datetime.now().strftime("%H:%M:%S")

    @staticmethod
    def now_hh_mm_ss_sss():
        return (datetime.datetime.now().strftime("%H:%M:%S:%f")[:-3])

    @staticmethod
    def now_hour():
        return int(datetime.datetime.now().strftime("%H"))

    @staticmethod
    def now_date():
        return datetime.datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def now_timestamp():
        return datetime.datetime.now().strftime("%Y-%m-%d__%H-%M")

    @staticmethod
    def now_Y_M_D_H_S():
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def now_day_of_week():
        return datetime.datetime.now().strftime("%A")

    @staticmethod
    def now_YYYYMMDD():
        return datetime.datetime.now().strftime("%Y%m%d")

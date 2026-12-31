import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, Any

from trading_core.file_manager import FileManager
from trading_core.trading_ledger import TradingLedger
from trading_core.runtime_manager import RuntimeManager
from trading_utils import ib_posttrade
from trading_core import engine_cycle
logger = logging.getLogger(__name__)


@dataclass
class DataSaverManager:
    ib_dir: str
    ib_archive_dir: str
    app_config: Dict[str, Any]
    application_state: Dict[str, Any]
    _last_save_times: Dict[str, float] = field(default_factory=dict)

    # -------------------------------------------------
    # Internal throttling logic
    # -------------------------------------------------
    def _should_run(self, key: str, min_interval_sec: int, force: bool, skip_first: bool = False) -> bool:
        if force:
            self._last_save_times[key] = time.time()
            return True

        now = time.time()
        last = self._last_save_times.get(key)

        if last is None:
            self._last_save_times[key] = now
            if skip_first:
                logger.debug(f"[DataSaver] {key} first call skipped")
                return False
            return True

        if (now - last) >= min_interval_sec:
            self._last_save_times[key] = now
            return True

        return False
    # -------------------------------------------------
    # One-shot save (callable manually if needed)
    # -------------------------------------------------

    def save_application_state(self, ib, force: bool = False) -> None:
        # 1) application_state (cheap)
        FileManager.save_named_json(self.application_state, "application_state")
        return

    async def save_ib_files(self, ib, force: bool = False) -> None:

        # 2) IB post-trade dfs (expensive - > throttled)
        ib_interval = self.app_config.get("intervals", {}).get("save_ib_files", 0)
        if ib_interval ==0:
            ib_interval = 60 * 1  # default to 1 minutes

        if self._should_run("save_ib_files", ib_interval, force, skip_first=True):
            logger.info("[DataSaverManager] Saving IB dataframes ...")
            await ib_posttrade.save_ib_dfs_async(self.ib_dir, ib)
            logger.info("[DataSaverManager] Finished Saving IB dataframes ...")

        logger.info(f"[DataSaverManager] Save completed (force={force})")

    async def archive_ib_files(self) -> None:
        logger.info("[DataSaverManager] Archiving IB files ...")
        ib_posttrade.archive_ib_files(self.ib_dir, self.ib_archive_dir)
        logger.info("[DataSaverManager] Finished archiving IB files ...")

    async def save_once(self, ib, force: bool = False) -> None:

        logger.info(f"[DataSaverManager] Save completed (force={force})")

    # -------------------------------------------------
    # Background loop (manager-owned)
    # -------------------------------------------------
    async def run(self, ib, interval_sec: int = 60) -> None:
        while True:

            try:
                if engine_cycle.should_exit(application_state=self.application_state):
                    logger.info("[market_session_guard_loop] change force_save as exit is requested ... .")
                    force_save = True
                else:
                    force_save = False

                self.save_application_state(ib)
                await self.save_ib_files(ib, force=force_save)

                if not self.application_state.get("is_save_time", True) and force_save == False:  # skip saving if not save time or not forced
                    logger.info("[DataSaverManager] not is_save_time ... skipping save")
                    await asyncio.sleep(interval_sec)
                    continue

                logger.info("[DataSaverManager] Running save_dfs_from_trading_ledger ...")
                # run in a worker thread: the csv/tabulate writing takes 5+ s and would freeze the engine loop
                await asyncio.to_thread(self.save_dfs_from_trading_ledger)
                logger.info("[DataSaverManager] Finished save_dfs_from_trading_ledger ...")

                logger.info("DataSaverManager] Running save_once ...")
                await self.save_once(ib, force=force_save)
                logger.info("[DataSaverManager] Finished save_once ...")

                if RuntimeManager.is_due("archive_ib", min_time_hhmm=1550):
                    await self.archive_ib_files()

                if engine_cycle.should_exit(application_state=self.application_state):
                    logger.info("[market_session_guard_loop] Exiting as requested.")
                    break

                await asyncio.sleep(interval_sec)

            except Exception as e:
                logger.exception(f"@@@ [DataSaverManager] Unexpected error {e}")
                await asyncio.sleep(interval_sec)

    def save_dfs_from_trading_ledger(self):
        # the readable -txt.csv copy is heavy to build (~500 MB, slowed the engine ~5x after 14:00 on 12-30),
        # so build it once a day after the close; the csv itself is saved every minute
        save_tabular = RuntimeManager.is_due("SAVE_LEDGER_TABULAR", interval_sec=1 * 3600, min_time_hhmm=1600)
        for df_stat in TradingLedger.get_all_dataframe_stats():
            df_name = df_stat['name']
            df = TradingLedger.get_dataframe(df_name)
            logger.info(f"[DataSaverManager] Saving from TradingLedger {df_name} ...")
            FileManager.save_my_df(df, df_name, mode='a', drop_duplicates=True, save_tabular=save_tabular, min_interval_sec=60)
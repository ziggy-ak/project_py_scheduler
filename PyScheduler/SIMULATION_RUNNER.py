"""
SIMULATION_RUNNER.py — сборщик сценария (Composition Root).

Сценарии v1 (явная граница пресетов):
    simple — одна модель трафика на UE, буфер по флагу.
    qos    — Layered-буфер + предустановленный набор bearer'ов.
"""
import numpy as np
from typing import Callable, Dict, List, Optional

from ISimulationRunner import ISimulationRunner
from SIMULATION_MANAGER import (
    SimulationManager, StatisticsConfig, LevelsConfig, MetricLevel, StatsManager,
)
from BS_MODULE import BaseStation
from UE_MODULE import UECollection
from RES_GRID import RES_GRID_LTE
from SCHEDULER import SchedulerInterface
from MOBILITY_MODEL import MapBorders, MobilityInterface
from CHANNEL_MODEL import ChannelInterface, ChannelModel
from TRAFFIC_MODEL import TrafficModelFactory
import GLOBALS


class SimulationRunner(ISimulationRunner):
    """Реализация сборщика сценария."""

    # Пресет qos: (QCI, доля от traffic.packet_rate).
    # Сумма долей = 1.0 → нагрузка совпадает со сценарием simple.
    _QOS_PRESET = (
        (1, 0.2),   # VoIP, GBR
        (5, 0.2),   # IMS, non-GBR, приоритет 1
        (9, 0.6),   # Default, best-effort
    )

    _LEVEL_MAP = {
        "none": MetricLevel.NONE,
        "basic": MetricLevel.BASIC,
        "advanced": MetricLevel.ADVANCED,
        "full": MetricLevel.FULL,
    }

    def __init__(self, sm_factory: Callable[[], SimulationManager] = SimulationManager):
        self._sm_factory = sm_factory

    def run(self, spec) -> str:
        """Собрать сценарий, запустить симуляцию, вернуть file_prefix."""
        # 1. Глобальное состояние
        self._setup_seed_and_map(spec)

        # 2. Граф объектов ядра
        bs = self._build_bs(spec)
        ues = self._build_ues(spec, bs)
        grid = self._build_grid(spec, bs)
        scheduler = self._build_scheduler(spec, grid, bs)
        stats = self._build_stats(spec, scheduler)

        # 3. Передача в SM
        sm = self._sm_factory()
        sm.set_base_station(bs)
        sm.set_ue_collection(ues)
        sm.set_lte_grid(grid)
        sm.set_scheduler(scheduler)
        sm.set_stats_manager(stats)
        sm.set_sim_duration(spec.duration)
        sm.set_upd_interval(spec.update_interval)
        sm.set_mobility_interval(spec.mobility_interval)
        sm.set_channel_interval(spec.channel_interval)

        # 4. Модели
        ues.SET_MOBILITY_MODEL(spec.mobility_model)
        self._setup_traffic(sm, ues, spec)

        # 5. Запуск (verbose строго по флагу)
        if spec.verbose:
            sm.enable_verbose_log(to_file=False)
        sm.start_simulation()

        # 6. Префикс для API
        return spec.stats.file_prefix
    
    def _setup_seed_and_map(self, spec) -> None:
        """
        Сброс глобального состояния перед прогоном.
        SEED присваивается всегда (включая None) для изоляции прогонов.
        Словари ChannelModel очищаются для детерминизма.
        """
        GLOBALS.SEED = spec.seed
        GLOBALS.CURRENT_TIME = 0
        if spec.seed is not None:
            np.random.seed(spec.seed)

        ChannelModel.SHADOW_FADING_INFO.clear()
        ChannelModel.CHANNEL_COND_INFO.clear()
        ChannelModel.O2I_INFO.clear()

        MapBorders.reset()
        MapBorders(spec.ues.x_min, spec.ues.x_max, spec.ues.y_min, spec.ues.y_max)

    def _build_bs(self, spec) -> BaseStation:
        """
        Создать БС. Режим буфера выводится из сценария:
        для qos всегда Layered, иначе — по флагу пользователя.
        """
        return BaseStation(
            x=spec.bs.x,
            y=spec.bs.y,
            height=spec.bs.height,
            frequency_GHz=spec.bs.frequency_GHz,
            bandwidth=spec.bs.bandwidth,
            use_simple_buffer=spec.bs.use_simple_buffer and spec.scenario == "simple",
            ch_model_type=spec.bs.ch_model_type,
            enable_tdl=spec.bs.enable_tdl,
        )

    def _build_ues(self, spec, bs) -> UECollection:
        ues = UECollection()
        ues.ADD_RANDOM_USERS(
            num_ue=spec.ues.count,
            x_min=spec.ues.x_min, x_max=spec.ues.x_max,
            y_min=spec.ues.y_min, y_max=spec.ues.y_max,
            ue_class=spec.ues.ue_class,
        )
        ues.REG_USERS_TO_BS(bs)
        return ues

    def _build_grid(self, spec, bs) -> RES_GRID_LTE:
        num_frames = int(np.ceil(spec.duration / 10))
        return RES_GRID_LTE(bandwidth=bs.bandwidth, num_frames=num_frames)

    def _build_scheduler(self, spec, grid, bs):
        return SchedulerInterface.create(
            algorithm=spec.scheduler.algorithm,
            lte_grid=grid,
            bs=bs,
            max_dl_ue_tti=spec.scheduler.max_dl_ue_tti,
            pcfich=spec.scheduler.pcfich,
            max_dl_cce_allowance=spec.scheduler.max_dl_cce_allowance,
            window_size=spec.scheduler.window_size,
            enable_window=spec.scheduler.enable_window,
            verbose=spec.verbose,
            verbose_pdcch=spec.verbose,
        )

    def _build_stats(self, spec, scheduler) -> Optional[StatsManager]:
        """
        Собрать StatsManager. Возвращает None при stats.enabled=False.
        history_max_len считается из duration/collect_interval.
        """
        if not spec.stats.enabled:
            return None

        snapshots = int(np.ceil(spec.duration / spec.stats.collect_interval))
        stats_cfg = StatisticsConfig(
            collect_interval=spec.stats.collect_interval,
            levels=LevelsConfig(
                scheduler=self._LEVEL_MAP[spec.stats.scheduler_level],
                amc=self._LEVEL_MAP[spec.stats.amc_level],
                pdcch=self._LEVEL_MAP[spec.stats.pdcch_level],
                qos=self._LEVEL_MAP[spec.stats.qos_level],
            ),
            history_max_len=max(1, snapshots),
            file_prefix=spec.stats.file_prefix,
        )
        return StatsManager(scheduler, stats_cfg)

    def _setup_traffic(self, sm, ues, spec) -> None:
        if spec.scenario == "simple":
            for ue in ues.GET_ALL_USERS():
                sm.setup_ue_traffic(
                    ue_id=ue.UE_ID,
                    model_type=spec.traffic.model_type,
                    packet_rate=spec.traffic.packet_rate,
                )
        elif spec.scenario == "qos":
            sm.setup_traffic_profiles(self._build_qos_profiles(ues, spec))

    def _build_qos_profiles(self, ues, spec) -> List[Dict]:
        """
        Развернуть пресет в список профилей для setup_traffic_profiles.
        packet_rate ограничен снизу 1.0 (защита от деления на ноль).
        """
        profiles = []
        for ue in ues.GET_ALL_USERS():
            bearers = []
            for qci, share in self._QOS_PRESET:
                bearers.append({
                    "model_type": spec.traffic.model_type,
                    "qci": qci,
                    "packet_rate": max(1.0, spec.traffic.packet_rate * share),
                })
            profiles.append({"ue_id": ue.UE_ID, "bearers": bearers})
        return profiles

    # ==================================================================
    # СПРАВОЧНИКИ ДЛЯ API
    # ==================================================================

    def list_scenarios(self) -> List[str]:
        return ["simple", "qos"]

    def list_algorithms(self) -> List[str]:
        return SchedulerInterface.available_algorithms()

    def list_channel_models(self) -> List[str]:
        return list(ChannelInterface.get_conditions().keys())

    def list_traffic_models(self) -> List[str]:
        return TrafficModelFactory.get_available_models()

    def list_mobility_models(self) -> List[str]:
        return list(MobilityInterface.get_models().keys())

    def get_qos_preset(self) -> List[Dict]:
        """Структура пресета для отображения в CLI."""
        return [
            {"qci": qci, "share": share}
            for qci, share in self._QOS_PRESET
        ]
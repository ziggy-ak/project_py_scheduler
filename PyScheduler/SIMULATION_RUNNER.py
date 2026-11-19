"""
SIMULATION_RUNNER.py — сборщик сценария (Composition Root).
"""
import numpy as np
from typing import Callable, List

from ISimulationRunner import ISimulationRunner
from SIMULATION_MANAGER import SimulationManager, StatisticsConfig, LevelsConfig, MetricLevel, StatsManager
from BS_MODULE import BaseStation
from UE_MODULE import UECollection
from RES_GRID import RES_GRID_LTE
from SCHEDULER import SchedulerInterface
from MOBILITY_MODEL import MapBorders, MobilityInterface
from CHANNEL_MODEL import ChannelInterface
from TRAFFIC_MODEL import TrafficModelFactory
import GLOBALS


class SimulationRunner(ISimulationRunner):
    """Реализация сборщика сценария."""

    def __init__(self, sm_factory: Callable[[], SimulationManager] = SimulationManager):
        """
        Args:
            sm_factory: фабрика для создания SimulationManager.
                        По умолчанию — настоящий SimulationManager.
                        Для тестов можно передать FakeSimulationManager.
        """
        self._sm_factory = sm_factory


    def run(self, spec) -> str:
        """Собрать сценарий, запустить SM, вернуть file_prefix."""
        # 1. Сид и границы карты
        self._setup_seed_and_map(spec)

        # 2. Создание объектов ядра
        bs = self._build_bs(spec)
        ues = self._build_ues(spec, bs)
        grid = self._build_grid(spec, bs)
        scheduler = self._build_scheduler(spec, grid, bs)
        stats = self._build_stats(spec, scheduler)

        # 3. Создание SM и передача ему готовых объектов
        sm = self._sm_factory()
        sm.set_base_station(bs)
        sm.set_ue_collection(ues)
        sm.set_lte_grid(grid)                    # сеттер нужен от Саши
        sm.set_scheduler(scheduler)              # измененный сеттер от Саши
        sm.set_stats_manager(stats)              # сеттер нужен от Саши
        sm.set_sim_duration(spec.duration)
        sm.set_upd_interval(spec.update_interval)
        sm.set_mobility_interval(spec.mobility_interval)
        sm.set_channel_interval(spec.channel_interval)

        # 4. Настройка моделей
        ues.SET_MOBILITY_MODEL(spec.mobility_model)
        self._setup_traffic(sm, ues, spec)

        # 5. Запуск
        sm.enable_verbose_log(to_file=False)
        sm.start_simulation()

        # 6. Возврат file_prefix для API
        return spec.stats.file_prefix

    def _setup_seed_and_map(self, spec):
        if spec.seed is not None:
            GLOBALS.SEED = spec.seed
            np.random.seed(spec.seed)
        MapBorders._instance = None
        MapBorders(spec.ues.x_min, spec.ues.x_max, spec.ues.y_min, spec.ues.y_max)

    def _build_bs(self, spec) -> BaseStation:
        return BaseStation(
            x=spec.bs.x,
            y=spec.bs.y,
            height=spec.bs.height,
            frequency_GHz=spec.bs.frequency_GHz,
            bandwidth=spec.bs.bandwidth,
            use_simple_buffer=spec.bs.use_simple_buffer,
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
        )

    def _build_stats(self, spec, scheduler):
        level_map = {
            "none": MetricLevel.NONE,
            "basic": MetricLevel.BASIC,
            "advanced": MetricLevel.ADVANCED,
            "full": MetricLevel.FULL,
        }
        stats_cfg = StatisticsConfig(
            collect_interval=spec.stats.collect_interval,
            levels=LevelsConfig(
                scheduler=level_map[spec.stats.scheduler_level],
                amc=level_map[spec.stats.amc_level],
                pdcch=level_map[spec.stats.pdcch_level],
            ),
            file_prefix=spec.stats.file_prefix,
        )
        return StatsManager(scheduler, stats_cfg)

    def _setup_traffic(self, sm, ues, spec):
        if spec.scenario == "simple":
            for ue in ues.GET_ALL_USERS():
                sm.setup_ue_traffic(
                    ue_id=ue.UE_ID,
                    model_type=spec.traffic.model_type,
                    packet_rate=spec.traffic.packet_rate,
                )
        elif spec.scenario == "qos":
            raise NotImplementedError("Сценарий 'qos' пока не реализован!")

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
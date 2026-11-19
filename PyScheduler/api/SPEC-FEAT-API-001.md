# SPEC-FEAT-API-001 — API-модуль: контракт и интерфейсы

**Ответственный:** Александр К. (ziggy-ak)
**Статус:** Актуально (архитектура v2)
**Обновлено:** 08-11-2026
**Связано:** планёрки (24.10, 29.10), Code Review (07.11)

---

## 1. Назначение и архитектурная цепочка

API-модуль — прослойка между внешними интерфейсами (CLI, FastAPI) и ядром симулятора. Он принимает `SimulationSpec`, валидирует его, передает в `SimulationRunner` и возвращает `SimulationResult`.

**Ключевое требование (архитектура v2):**
API не занимается созданием объектов ядра. Сборка сценария вынесена в `SimulationRunner`. `SimulationManager` остается оркестратором TTI-цикла.

### Целевая цепочка вызовов
```mermaid
flowchart TB
    CLI["CLI (Ника) / Web"]
    API["SimulationAPI<br/>(ISimulationAPI)"]
    Runner["SimulationRunner<br/>(ISimulationRunner)"]
    SM["SimulationManager<br/>(ISimulationManager)"]
    CORE["Ядро (BS, UE, Scheduler, Grid, Stats)"]

    CLI -->|"SimulationSpec"| API
    API -->|"runner.run(spec)"| Runner
    Runner -->|"создает объекты и передает их"| SM
    Runner -->|"напрямую импортирует для сборки"| CORE
    SM -->|"крутит TTI (вызывает методы)"| CORE
    API -.->|"читает CSV"| CORE
```

---

## 2. Архитектура и разделение ответственности

### 2.1. AS-IS (Проблемы текущего `dev`)
1. **God Object в `SimulationManager`:** Сам создает `RES_GRID`, `Scheduler`, буферы и крутит TTI.
2. **Жесткая связка (Coupling):** API вынужден знать, как инстанцировать `SimulationManager`.
3. **Отсутствие сценариев:** `SimulationSpec` не описывает трафик и mobility, API не может заменить `TEST_MODULES`.

### 2.2. TO-BE (Новая архитектура)
1. **`SimulationAPI`** — только валидация и парсинг результатов. Не знает про ядро. Получает `runner_factory` через DI.
2. **`SimulationRunner`** — **Composition Root**. Принимает конфиг, создает BS, UE, Grid, Scheduler, настраивает модели (Traffic, Mobility). Собирает `SimulationManager`.
3. **`SimulationManager`** — **Оркестратор**. Получает готовые объекты. Его задача — цикл `for tti in range(...)` и вызов методов в правильном порядке.
4. **Интерфейсы (Protocol)**: API и Runner не заставляют владельцев ядра (Тимура, Андрея) наследоваться от ABC. Используется `typing.Protocol` (Consumer-Driven Contracts).

---

## 3. Публичные интерфейсы (Зона API)

### 3.1. `ISimulationAPI` (ABC)
Единственный контракт, который видит CLI.
*Важно: ABC здесь — это контракт, а не промежуточный актор. Вызовы поступают напрямую объекту.*

```python
from abc import ABC, abstractmethod
from typing import List

class ISimulationAPI(ABC):
    @abstractmethod
    def run(self, spec: SimulationSpec) -> SimulationResult: ...
    
    @abstractmethod
    def validate(self, spec: SimulationSpec) -> List[str]: ...
    
    @abstractmethod
    def list_scenarios(self) -> List[str]: ...
    
    @abstractmethod
    def list_algorithms(self) -> List[str]: ...
    
    @abstractmethod
    def list_channel_models(self) -> List[str]: ...
    
    @abstractmethod
    def list_traffic_models(self) -> List[str]: ...
    
    @abstractmethod
    def list_mobility_models(self) -> List[str]: ...
```

### 3.2. `ISimulationRunner` (ABC)
Контракт для API. Скрывает всю «грязную работу» по сборке.

```python
from abc import ABC, abstractmethod
from typing import List

class ISimulationRunner(ABC):
    @abstractmethod
    def run(self, spec: SimulationSpec) -> str:
        """Собирает сценарий, запускает SM, возвращает file_prefix."""
        ...
        
    @abstractmethod
    def list_algorithms(self) -> List[str]: ...
    # (остальные list_* методы по аналогии)
```

### 3.3. Dependency Injection в `SimulationAPI`
API не создает Runner жестко, а принимает фабрику.

```python
class SimulationAPI(ISimulationAPI):
    def __init__(self, runner_factory: Callable[[], ISimulationRunner]):
        self._runner_factory = runner_factory

    def run(self, spec: SimulationSpec) -> SimulationResult:
        errors = self.validate(spec)
        if errors:
            raise ValueError(f"Ошибка валидации конфига: {errors}")
            
        runner = self._runner_factory()
        file_prefix = runner.run(spec)
        
        # Дальше API парсит файлы и собирает SimulationResult
        ...
```
*Bootstrap (создание `SimulationAPI(runner_factory=SimulationRunner)`) происходит во внешней точке сборки (в CLI ).*

---

## 4. Требования к интеграции (Контракты сборки)

Для работы `SimulationRunner` требуется точечное согласование с владельцами модулей (без переписывания их кода на ABC).

### 4.1. Взаимодействие с `SimulationManager` (Зона Саши)
`SimulationManager` должен перестать быть фабрикой и стать чистым оркестратором.
*   **Что нужно:** Метод для передачи готового `RES_GRID` (например, `set_lte_grid()`). Удаление создания `Scheduler` и `RES_GRID` из `start_simulation()`. Возможность передать готовый `StatsManager`.
*   **Что есть:** Сеттеры `set_base_station()`, `set_ue_collection()`, `set_scheduler()`, `set_sim_duration()`.

### 4.2. Взаимодействие с `SCHEDULER` (Зона Тимура)
*   **Что нужно:** Исправить баг в `available_algorithms()`, чтобы он возвращал имена, которые реально создает фабрика `create()` (включая `FD_BCQI`, `FD_PF`, QoS-планировщики).
*   **Что есть:** Фабрика `SchedulerInterface.create(...)` и метод `schedule(tti, users)`.

### 4.3. Взаимодействие с `BS_MODULE` и `UE_MODULE`
*   **Что нужно:** Ничего не требуется. Runner использует существующий конструктор `BaseStation(...)`, метод `REG_UE()`, а также `UECollection()` и `ADD_RANDOM_USERS()`. Никаких наследований от ABC не нужно.

### 4.4. Взаимодействие с RNG (Зона Богдана)
На данный момент RNG работает через глобальное состояние (`GLOBALS.SEED` и `numpy.random`).
*   **Сейчас:** `SimulationRunner` принимает `spec.seed` и выставляет `GLOBALS.SEED` перед созданием моделей.
*   **Задел на будущее:** Когда независимый RNG-модуль будет готов, `SimulationRunner` возьмет на себя роль DI-инжектора. Раннер будет инициализировать RNG и передавать его в модели (BS, UE, Channel, Traffic) при их создании. API и `SimulationSpec` (поле `seed`) при этом не изменятся.

---

## 5. Конфигурация `SimulationSpec`

Для соответствия `TEST_MODULES` и требованиям Ники (выбор QoS), в конфиг добавляются сценарии.

### 5.1. Явная граница сценариев (v1)
*   **`simple`** — Poisson-трафик, `SimpleBuffer`, все UE одного класса.
*   **`qos`** — Layered Buffer, профили bearers, QCI.

### 5.2. Структура конфигурации (Контракт полей)

`SimulationSpec` должен содержать следующие поля. Конкретная реализация (dataclass) находится в `API_MODULE.py`.

**Общие параметры симуляции:**
| Поле | Тип | По умолчанию | Описание |
| :--- | :--- | :--- | :--- |
| `duration` | `int` | `5000` | Длительность (TTI) |
| `update_interval` | `int` | `1` | Интервал обновления UE |
| `mobility_interval`| `int` | `500` | Интервал обновления мобильности |
| `channel_interval` | `int` | `1` | Интервал обновления SINR |
| `seed` | `Optional[int]`| `None` | Сид для RNG |
| `verbose` | `bool` | `False` | Флаг логирования |
| `scenario` | `str` | `"simple"` | Сценарий (`simple` \| `qos`) |
| `mobility_model` | `str` | `"RandomWaypoint"`| Модель движения |

**Вложенные конфиги (DTO):**
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `bs` | `BSConfig` | Параметры базовой станции |
| `ues` | `UEConfig` | Параметры пользователей |
| `scheduler` | `SchedulerConfig` | Параметры планировщика |
| `stats` | `StatsConfig` | Параметры сбора статистики |
| `traffic` | `TrafficConfig` | Параметры генерации трафика (новое) |

**Новый вложенный конфиг `TrafficConfig`:**
| Поле | Тип | По умолчанию | Описание |
| :--- | :--- | :--- | :--- |
| `model_type` | `str` | `"Poisson"` | Тип модели (`Poisson`, `OnOff`, `MMPP`) |
| `packet_rate` | `float` | `5000.0` | Интенсивность пакетов (для `simple`) |

В CLI эти поля мапятся на флаги. В API они разворачиваются через `asdict()` и передаются в `SimulationRunner`.

---

## 6. Валидация (Разделение контракта)

Согласно п.6 замечаний Кирилла, убираем дублирование и противоречия.

1. **Базовые инварианты (`__post_init__`):**
   Обеспечивают типизированную конфигурацию. Если `duration <= 0` или `count <= 0` — кидается `ValueError` при создании объекта `SimulationSpec`. Это ошибка программиста.
2. **Совместимость параметров (`API.validate()`):**
   Проверяет логическую совместимость (существует ли алгоритм `FD_PF`, валидна ли модель канала, подходит ли сценарий). Возвращает `List[str]` с диагностикой для CLI.
3. **Запуск (`API.run()`):**
   Если `validate()` вернул непустой список, `run()` выбрасывает специализированное исключение (например, `SimulationValidationError`) или `ValueError`.

---

## 7. Результат `SimulationResult`
*   API формирует результат **только из файлов** (CSV/JSON).
*   Парсинг файлов (`_parse_stats_files`) осуществляется приватными методами API.
*   **JFI (Jain's Fairness Index)** в перспективе должен читаться из файла, который генерирует StatsManager (после его выноса Сашей).

---

## 8. Единый источник истины (Реестр алгоритмов)

В `API_MODULE.py` **запрещено** хардкодить списки алгоритмов или моделей.
*   `API.list_algorithms()` делегирует вызов в `Runner.list_algorithms()`.
*   `Runner.list_algorithms()` делегирует вызов в `SchedulerInterface.available_algorithms()`.
*   **Задача для Тимура:** Починить `available_algorithms()` в `SCHEDULER.py`.

---

## 9. Структура файлов проекта
```text
PyScheduler/
├── API_MODULE.py           # Твой: API, DTO (Spec/Result), валидация.
├── ISimulationRunner.py    # Твой: ABC для Раннера.
├── SIMULATION_RUNNER.py    # Твой: Сборщик (Composition Root).
├── ISimulationManager.py   # Твой: ABC (только start_simulation) для Саши.
├── SIMULATION_MANAGER.py   # Сашин: Оркестратор TTI.
├── SCHEDULER.py            # Тимура: Ядро.
└── tests/
    ├── test_api_config.py
    └── test_api_runner.py
```

---

## 10. Этапы реализации (Неделя 9)

1.  **Переработка `SimulationSpec`:** Добавить `scenario`, `traffic`, `mobility_model`. - Сделано.
2.  **Написание `ISimulationRunner` и `SIMULATION_RUNNER`:** Перенос логики из `TEST_MODULES.sim_with_manager()` в методы `_build_*` - Сделано.
3.  **Рефакторинг `API_MODULE.py`:** Внедрение DI (`runner_factory`), удаление хардкода списков, делегирование в Runner. - Сделано
4.  **Синхронизация с Сашей:** Договориться, что из `SIMULATION_MANAGER.py` убирается создание `RES_GRID`/`Scheduler` и внедряется получение готовых объектов.
5.  **Репорт Тимуру:** Запрос на исправление `available_algorithms()`. - Сделано и Исправлено.
6.  **Интеграционный тест:** `spec -> API -> Runner -> FakeSM -> Result`.

---

## 11. Критерии готовности
*   `API_MODULE.py` не импортирует ничего, кроме `ISimulationRunner` и стандартной библиотеки.
*   `SIMULATION_RUNNER.py` умеет собирать сценарии `simple` и `qos`.
*   `pytest` проходит (валидация + тесты с `FakeRunner`).
*   Схемы в документации отражают 5-слойную архитектуру (без вызовов через ABC).
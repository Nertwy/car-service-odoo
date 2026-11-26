# СТО — замовлення-наряди на Odoo 18

Пет-проєкт: повний цикл роботи автосервісу з клієнтом. Заявка із сайту або з Telegram
потрапляє лідом у CRM, менеджер створює замовлення-наряд, механік веде його за етапами,
клієнт отримує PDF. Через пів року після видачі CRM сама створює лід «пора на ТО».

## Про проєкт

**Стек:** Odoo 18.0, PostgreSQL 16, Docker Compose. Локально — Python 3.12 лише для
інструментів розробки (ruff, pre-commit); сам Odoo працює в контейнері.

**Модуль:** `addons/car_service`, залежить від `crm` і `mail`.

**Мова інтерфейсу:** українська. Джерельні рядки — англійською, переклад — в
`i18n/uk.po`. Код і коментарі — англійською.

### Моделі

| Модель | Призначення |
|---|---|
| `car.vehicle` | автомобіль: державний номер, VIN, марка, модель, рік, власник |
| `car.service.order` | замовлення-наряд: авто, механік, пробіг, дати, скарга, етап |
| `car.service.line` | рядок замовлення: робота або запчастина, кількість, ціна, сума |

### Етапи замовлення

`Прийнято → Діагностика → Ремонт → Готово → Видано` або `Скасовано`.

### Статус розробки

| # | Етап | Статус |
|---|---|---|
| 0 | Каркас: Docker, git, порожній модуль | ✅ |
| 1 | Моделі та інтерфейс | ✅ |
| 2 | Логіка: етапи, суми, обмеження | ⏳ |
| 3 | CRM: chatter, cron прострочення й нагадування про ТО | ⏳ |
| 4 | API `POST /api/service_request` | ⏳ |
| 5 | PDF замовлення-наряду | ⏳ |
| 6 | Telegram-скрипт | ⏳ |
| 7 | Демо-дані, README, скриншоти | ⏳ |
| 8 | Тести, ревʼю, реліз | ⏳ |

## Як запустити

### Вимоги

- Docker і Docker Compose
- [uv](https://docs.astral.sh/uv/) — опційно, лише для лінтера

### 1. Змінні оточення

```bash
cp .env.example .env
```

За потреби зміни логін і пароль Postgres у `.env`.

### 2. Підняти стек

```bash
docker compose up -d
```

Перший запуск завантажить образи `odoo:18.0` і `postgres:16`.

### 3. Відкрити Odoo

http://localhost:8070

Під час першого входу створи базу:

- **Master Password:** `admin` (з `config/odoo.conf`, лише для розробки)
- **Database Name:** `car_service`
- **Email / Password:** адміністратор
- **Demo data:** увімкнути

### 4. Установити модуль

Apps → *Update Apps List* → знайди **Автосервіс** → *Install*.

Або з консолі:

```bash
make install
```

### Оновлення модуля після змін

```bash
make update
```

### Тести

```bash
make test
```

### Корисні команди

```bash
make up       # підняти стек
make down     # зупинити
make logs     # логи Odoo
make shell    # Odoo shell
make psql     # psql у базі car_service
make lint     # ruff
make types    # mypy
```

### Зупинка

```bash
docker compose down        # зупинити контейнери
docker compose down -v     # разом із базою та filestore
```

## Структура

```text
.
├── addons/car_service/     # модуль Odoo
│   ├── models/             # моделі та бізнес-логіка
│   ├── views/              # XML-вʼюхи
│   ├── security/           # групи й права доступу
│   ├── data/               # cron, sequences
│   ├── i18n/               # переклади (uk.po)
│   ├── report/             # QWeb-звіти
│   ├── controllers/        # HTTP API
│   └── tests/              # тести
├── config/odoo.conf        # конфіг Odoo для Docker
├── docker-compose.yml
├── Makefile                # обгортки над docker compose exec
├── .env.example
├── AGENTS.md               # правила для AI-агента
└── README.md
```

## Розробка

Локальний Python потрібен лише для лінтера: сервер Odoo запускається в Docker.

```bash
uv venv --python 3.12
uv sync
uv run ruff check .
```

## Ліцензія

LGPL-3 — як у модулів Odoo.

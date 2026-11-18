# API: все эндпоинты

Все запросы клиентов идут через API Gateway `http://localhost:8000`. Интерактивная документация (Swagger UI,
все сервисы в одном месте): **http://localhost:8000/docs**. OpenAPI-спецификации лежат в `docs/openapi/`.

Доступ: **публичный** — без токена; **JWT** — заголовок `Authorization: Bearer <access_token>`;
**admin** — JWT с ролью admin; **internal** — только между сервисами (gateway наружу не пропускает).

## API Gateway

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/docs` | публичный | Swagger UI всех сервисов |
| GET | `/api/status` | публичный | Готовность всех сервисов (их `/ready`) |
| GET | `/api/orders/{order_id}/summary` | JWT | Агрегация: заказ + платёж одним запросом |
| GET | `/health`, `/ready` | — | Состояние gateway (Redis) |
| * | `/api/...` | по сервису | Проксирование в сервис по префиксу пути |

## Auth Service

Регистрация, вход, JWT (RS256), refresh-токены, роли.

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| POST | `/api/auth/register` | публичный | Регистрация покупателя |
| POST | `/api/auth/login` | публичный | Вход: access-токен (JWT, 15 мин) + refresh-токен |
| POST | `/api/auth/refresh` | публичный | Новая пара токенов по refresh-токену (ротация) |
| POST | `/api/auth/logout` | публичный | Отозвать refresh-токен |
| GET | `/api/auth/me` | JWT | Кто я (данные из токена) |
| GET | `/api/auth/public-key` | публичный | Публичные ключи для проверки JWT (для gateway и сервисов) |
| GET | `/api/auth/users` | admin | Все учётные записи (admin) |
| PATCH | `/api/auth/users/{account_id}/role` | admin | Изменить роль (admin) |

## User Service

Профили покупателей и адреса доставки.

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| GET | `/api/users/me` | JWT | Мой профиль |
| PATCH | `/api/users/me` | JWT | Изменить профиль / адрес доставки |
| GET | `/api/users/{user_id}` | JWT | Профиль пользователя (свой или admin) |
| GET | `/api/users` | admin | Все профили (admin) |
| GET | `/internal/users/{user_id}` | internal | Профиль для других сервисов (order-service) |

## Product Service

Каталог товаров, категории, складские остатки и резервирование под заказы.

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| GET | `/api/products` | публичный | Каталог: поиск, фильтры, пагинация |
| POST | `/api/products` | admin | Создать товар (admin) |
| GET | `/api/products/{product_id}` | публичный | Карточка товара |
| PATCH | `/api/products/{product_id}` | admin | Изменить товар / остаток (admin) |
| DELETE | `/api/products/{product_id}` | JWT | Снять товар с продажи (admin, мягкое удаление) |
| GET | `/api/categories` | публичный | Категории |
| POST | `/api/categories` | admin | Создать категорию (admin) |
| POST | `/internal/reservations` | internal | Атомарно зарезервировать товары под заказ (все или ничего) |
| POST | `/internal/reservations/{order_id}/release` | internal | Вернуть резерв на склад (компенсация) |

## Order Service

Оформление заказов, статусы, отмена.

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| POST | `/api/orders` | JWT | Оформить заказ |
| GET | `/api/orders` | JWT | Мои заказы (admin: all=true — все) |
| GET | `/api/orders/{order_id}` | JWT | Заказ (свой или admin) |
| POST | `/api/orders/{order_id}/cancel` | JWT | Отменить неоплаченный заказ |
| PATCH | `/api/orders/{order_id}/status` | admin | Отгрузка / доставка (admin) |
| GET | `/internal/orders/{order_id}` | internal | Заказ для других сервисов (payment-service) |

## Payment Service

Оплата заказов через платёжного провайдера (тестовый режим: токены tok_visa, tok_declined, …).

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| GET | `/api/payments/{order_id}` | JWT | Платёж по заказу |
| POST | `/api/payments/{order_id}/pay` | JWT | Оплатить заказ (тестовый токен карты) |
| GET | `/api/payments` | JWT | Мои платежи (admin: все) |

## Notification Service

Email-уведомления о регистрации, заказах и оплате (асинхронно, по событиям RabbitMQ).

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | — | Liveness: процесс жив |
| GET | `/ready` | — | Readiness: БД и брокер доступны |
| GET | `/api/notifications` | JWT | Мои уведомления (admin: all=true — все) |

## Формат ошибок

Все сервисы и gateway возвращают ошибки одинаково:

```json
{"error": {"code": "insufficient_stock", "message": "Not enough stock", "request_id": "5c57…",
 "details": [{"product_id": "…", "requested": 5, "available": 2}]}}
```

| HTTP | code (примеры) | Когда |
|---|---|---|
| 400 | `validation_error`, `address_required`, `bad_request` | неверные входные данные (в `details` — поля) |
| 401 | `unauthorized`, `invalid_token`, `token_expired`, `invalid_credentials` | нет/неверный/просроченный токен |
| 402 | `payment_declined` | платёж отклонён провайдером |
| 403 | `forbidden` | нет прав (не admin; /internal без токена) |
| 404 | `not_found`, `product_not_found`, `order_not_found`, `route_not_found` | ресурса нет (или он чужой) |
| 409 | `conflict`, `email_taken`, `insufficient_stock`, `invalid_status` | конфликт состояния |
| 429 | `rate_limited` | превышен лимит запросов (заголовок `Retry-After`) |
| 500 | `internal_error` | непредвиденная ошибка (stack trace — только в логе) |
| 502 | `upstream_error` | другой сервис ответил 5xx |
| 503 | `service_unavailable`, `upstream_unavailable`, `database_error` | сервис / БД недоступны |
| 504 | `upstream_timeout`, `provider_timeout` | сервис / платёжный провайдер не ответил вовремя |

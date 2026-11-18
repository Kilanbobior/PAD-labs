# Каталог событий (RabbitMQ)

Exchange `shop.events` (тип **topic**, durable). Routing key = тип события. У каждого сервиса-подписчика своя
durable-очередь `<service>.events`, привязанная только к нужным ему типам, и dead-letter очередь
`<service>.events.dlq` для сообщений, которые не удалось обработать за 3 попытки.

Конверт (одинаковый для всех событий):

```json
{
  "event_id": "9f1c…",                 // уникальный id — по нему потребитель отбрасывает повторы
  "type": "order.created",
  "occurred_at": "2026-11-17T10:18:47.639+00:00",
  "producer": "order-service",
  "request_id": "2ddb17a4…",           // id исходного HTTP-запроса — трассировка через все сервисы
  "data": { … }
}
```

| Событие | Публикует | Подписчики → что делают | data |
|---|---|---|---|
| `user.registered` | auth-service | user-service → создаёт профиль; notification-service → запоминает получателя, письмо «Добро пожаловать» | `user_id, email, full_name, role` |
| `user.profile_updated` | user-service | notification-service → обновляет имя/email получателя | `user_id, email, full_name` |
| `order.created` | order-service | payment-service → создаёт платёж `pending`; notification-service → письмо с составом заказа | `order_id, user_id, email, full_name, status, total, currency, items[]` |
| `payment.succeeded` | payment-service | order-service → статус `paid`, публикует `order.paid` | `payment_id, order_id, user_id, amount, currency, status` |
| `payment.failed` | payment-service | order-service → статус `cancelled`, публикует `order.cancelled`; notification-service → письмо | `… , reason` (`card_declined`, `insufficient_funds`, `amount_limit_exceeded`) |
| `order.paid` | order-service | product-service → резерв `committed` (списан окончательно); notification-service → письмо | `order_id, user_id, total, currency, payment_id` |
| `order.cancelled` | order-service | product-service → вернуть резерв на склад; payment-service → отменить `pending`-платёж; notification-service → письмо (если отменил покупатель) | `order_id, user_id, reason` (`customer` / `payment_failed`) |
| `order.shipped` | order-service | notification-service → письмо | `order_id, user_id, …` |
| `order.delivered` | order-service | notification-service → письмо | `order_id, user_id, …` |
| `product.price_changed` | product-service | — (задел: кэш цен, уведомления о скидках) | `product_id, old_price, new_price` |

## Гарантии доставки

* **Publisher:** transactional outbox — событие пишется в таблицу `outbox` в той же транзакции, что и данные,
  и публикуется фоновой задачей. Если RabbitMQ недоступен, события копятся и уходят после восстановления.
  Сообщения persistent, канал с publisher confirms.
* **Consumer:** ручной `ack` после успешной обработки; ошибка → повтор с задержкой (до 3 попыток) → DLQ.
  Обработка идемпотентна: `event_id` записывается в `processed_events` в той же транзакции, что и изменения,
  повторно доставленное событие пропускается.
* Итог — **at-least-once доставка + идемпотентные потребители = эффект exactly-once**.

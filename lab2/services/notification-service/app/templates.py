"""Тексты уведомлений по типам событий. Вернуть None — уведомление не нужно."""


def _items(d: dict) -> str:
    return "\n".join(f"  • {i['name']} × {i['quantity']} — {i['unit_price']} {d['currency']}" for i in d.get("items", []))


def render(event_type: str, d: dict, name: str) -> tuple[str, str] | None:
    short = d.get("order_id", "")[:8]
    if event_type == "user.registered":
        return ("Добро пожаловать в магазин!",
                f"Здравствуйте, {name}!\n\nВаш аккаунт создан. Добавьте адрес доставки в профиле — и можно делать заказы.")
    if event_type == "order.created":
        return (f"Заказ {short} оформлен",
                f"Здравствуйте, {name}!\n\nЗаказ {d['order_id']} оформлен и ожидает оплаты.\n\n{_items(d)}\n\n"
                f"Итого: {d['total']} {d['currency']}")
    if event_type == "order.paid":
        return (f"Заказ {short} оплачен", f"Здравствуйте, {name}!\n\nОплата {d['total']} {d['currency']} получена. "
                                         "Мы начали собирать заказ.")
    if event_type == "payment.failed":
        return (f"Оплата заказа {short} не прошла",
                f"Здравствуйте, {name}!\n\nОплата не прошла (причина: {d.get('reason')}). Заказ отменён, "
                "товары вернулись на склад — можно оформить заказ заново.")
    if event_type == "order.cancelled" and d.get("reason") == "customer":   # при неуспешной оплате уже есть письмо
        return (f"Заказ {short} отменён", f"Здравствуйте, {name}!\n\nЗаказ {d['order_id']} отменён по вашему запросу.")
    if event_type == "order.shipped":
        return (f"Заказ {short} отправлен", f"Здравствуйте, {name}!\n\nЗаказ {d['order_id']} передан в доставку.")
    if event_type == "order.delivered":
        return (f"Заказ {short} доставлен", f"Здравствуйте, {name}!\n\nЗаказ доставлен. Спасибо за покупку!")
    return None

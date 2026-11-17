from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    service_name: str = "order-service"
    database_url: str = "sqlite+aiosqlite:///./orders.db"
    user_service_url: str = "http://localhost:8002"
    product_service_url: str = "http://localhost:8003"


settings = Settings()

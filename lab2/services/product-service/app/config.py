from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    service_name: str = "product-service"
    database_url: str = "sqlite+aiosqlite:///./products.db"
    currency: str = "MDL"
    seed_catalog: bool = True          # заполнить каталог демо-товарами при первом запуске


settings = Settings()

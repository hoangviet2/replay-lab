from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Reads DATABASE_URL and JWT_SECRET from the environment.

    No defaults: a missing secret fails loudly instead of using a guessable one.
    """

    database_url: str
    jwt_secret: SecretStr

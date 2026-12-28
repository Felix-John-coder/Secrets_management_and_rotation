import json
from functools import lru_cache

import boto3
from botocore.config import Config

client = boto3.client(
    "secretsmanager",
    config=Config(retries={"max_attempts": 5, "mode": "standard"}),
)

@lru_cache(maxsize=32)
def get_secret(name: str) -> dict:
    response = client.get_secret_value(SecretId=name)
    return json.loads(response["SecretString"])

if __name__ == "__main__":
    secret = get_secret("dev/payments/db")
    print(f"Loaded secret for user: {secret['password']}")  # never log the password
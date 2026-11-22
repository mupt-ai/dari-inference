"""Create the local routing service login before migrations run.

Deployed, Terraform creates the routing_service login and the migrations grant
it routing_service_writer. Local Compose has no Terraform, so this creates the
same login with a development password; the migration grants it the role.
"""

import os

import psycopg

LOGIN = "routing_service"
PASSWORD = "routing_service_dev"
ROLE = "routing_service_writer"


def main() -> None:
    with psycopg.connect(
        host=os.environ["DATABASE_HOST"],
        port=os.environ["DATABASE_PORT"],
        dbname=os.environ["DATABASE_NAME"],
        user=os.environ["DATABASE_USER"],
        password=os.environ["DATABASE_PASSWORD"],
        autocommit=True,
    ) as connection:
        roles = {
            row[0]
            for row in connection.execute(
                "SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s)",
                (LOGIN, ROLE),
            )
        }
        if LOGIN not in roles:
            connection.execute(f"CREATE ROLE {LOGIN} LOGIN PASSWORD '{PASSWORD}'")
        # A database migrated before this login existed already has the role.
        if ROLE in roles:
            connection.execute(f"GRANT {ROLE} TO {LOGIN}")


if __name__ == "__main__":
    main()

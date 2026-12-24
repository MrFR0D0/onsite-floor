-- Creates the role under which the service works with the database, and lets it sign in.
--
-- The database image runs this file once, when it creates an empty database (see `compose.yaml`). A database that
-- exists already is not changed. The role gets no rights here: the migrations grant them, table by table.

-- Read the password from the environment of the container, so that it is not written in this file.
-- The name of the role is fixed: the migrations grant the rights to exactly this name.
\getenv app_password POSTGRES_APP_PASSWORD

CREATE ROLE onsite_floor_app LOGIN PASSWORD :'app_password';

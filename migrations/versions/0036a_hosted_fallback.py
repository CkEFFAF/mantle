"""Persist opt-in hosted routing and daily reservations for M3 background work."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0036a"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.hosted_model_preferences (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid PRIMARY KEY,
          account_id uuid,
          model text CHECK (pg_catalog.char_length(model) BETWEEN 1 AND 128),
          version integer NOT NULL DEFAULT 1 CHECK (version > 0),
          updated_at timestamptz NOT NULL,
          CHECK ((account_id IS NULL) = (model IS NULL)),
          FOREIGN KEY (account_id, owner_kind, owner_id)
            REFERENCES public.provider_accounts (id, owner_kind, owner_id)
            ON DELETE SET NULL (account_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.hosted_model_reservations (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          day date NOT NULL,
          reserved_microusd integer NOT NULL CHECK (reserved_microusd BETWEEN 1 AND 500000),
          settled_microusd integer CHECK (settled_microusd BETWEEN 0 AND reserved_microusd),
          PRIMARY KEY (owner_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX hosted_model_reservations_day_idx "
        "ON public.hosted_model_reservations (owner_id, day)"
    )
    for table in ("hosted_model_preferences", "hosted_model_reservations"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute(
        """
        CREATE FUNCTION public.mantle_update_hosted_preference() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          NEW.version := OLD.version + 1;
          IF NEW.account_id IS NULL THEN
            NEW.model := NULL;
          END IF;
          RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER hosted_model_preference_version BEFORE UPDATE ON public.hosted_model_preferences
        FOR EACH ROW EXECUTE FUNCTION public.mantle_update_hosted_preference()
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.hosted_model_preferences TO mantle_app")
    op.execute("GRANT SELECT, INSERT ON public.hosted_model_reservations TO mantle_app")
    op.execute("GRANT UPDATE (settled_microusd) ON public.hosted_model_reservations TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.hosted_model_reservations")
    op.execute("DROP TABLE public.hosted_model_preferences")
    op.execute("DROP FUNCTION public.mantle_update_hosted_preference()")

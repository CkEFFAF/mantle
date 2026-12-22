"""Record copies that moved between two devices over an overlay network."""

from alembic import op

from migrations.rls import maintenance

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.transfers DROP CONSTRAINT transfers_route_check;
        ALTER TABLE public.transfers ADD CONSTRAINT transfers_route_check
          CHECK (route IN ('direct_lan','direct_overlay','via_server','via_relay'));
    """)


def downgrade() -> None:
    with maintenance():
        op.execute("UPDATE public.transfers SET route='via_server' WHERE route<>'via_server'")
    op.execute("""
        ALTER TABLE public.transfers DROP CONSTRAINT transfers_route_check;
        ALTER TABLE public.transfers ADD CONSTRAINT transfers_route_check
          CHECK (route IN ('direct_lan','via_server','via_relay'));
    """)

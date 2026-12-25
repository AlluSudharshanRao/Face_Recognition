"""Groups of people named on the dashboard, instead of the three fixed ones.

Blocked, VIP and Staff become rows of ``person_groups``, with the alert rules they had (from the
``alerts`` setting, or the defaults), and everybody stays in the group they were in (it was kept in
``identities.metadata_json``). People can now be in several groups, and a group can be hidden.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261224_0014"
down_revision = "20261224_0013"
branch_labels = None
depends_on = None

_BUILT_IN = "('blocked', 'vip', 'staff')"


def upgrade() -> None:
    op.create_table(
        "person_groups",
        sa.Column("key", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("popup", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sound", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("send", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ux_person_groups_name", "person_groups", [sa.text("lower(name)")], unique=True)
    op.create_table(
        "identity_groups",
        sa.Column("identity_id", sa.UUID(), sa.ForeignKey("identities.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("group_key", sa.String(40), sa.ForeignKey("person_groups.key", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_identity_groups_group_key", "identity_groups", ["group_key"])
    # The three groups there were, with their default rules, then the rules changed on the dashboard.
    op.execute("""
        INSERT INTO person_groups (key, name, position, popup, sound, send) VALUES
            ('blocked', 'Blocked', 0, true, true, true),
            ('vip', 'VIP', 1, true, false, true),
            ('staff', 'Staff', 2, false, false, false)
    """)
    op.execute("""
        UPDATE person_groups g SET
            popup = coalesce((s.value -> g.key ->> 'popup')::boolean, g.popup),
            sound = coalesce((s.value -> g.key ->> 'sound')::boolean, g.sound),
            send = coalesce((s.value -> g.key ->> 'send')::boolean, g.send)
        FROM app_settings s
        WHERE s.key = 'alerts' AND jsonb_typeof(s.value -> g.key) = 'object'
    """)
    op.execute("UPDATE app_settings SET value = value - 'blocked' - 'vip' - 'staff' WHERE key = 'alerts'")
    # Everybody stays in their group.
    op.execute(f"""
        INSERT INTO identity_groups (identity_id, group_key)
        SELECT id, metadata_json ->> 'group' FROM identities WHERE metadata_json ->> 'group' IN {_BUILT_IN}
    """)
    op.execute("""
        UPDATE identities SET metadata_json = nullif(metadata_json - 'group', '{}'::jsonb)
        WHERE metadata_json ? 'group'
    """)


def downgrade() -> None:
    # Only the three groups the earlier version knows, one for each person: their most urgent.
    op.execute(f"""
        UPDATE identities i SET metadata_json = coalesce(i.metadata_json, '{{}}'::jsonb) || jsonb_build_object('group', x.key)
        FROM (
            SELECT DISTINCT ON (m.identity_id) m.identity_id, g.key
            FROM identity_groups m JOIN person_groups g ON g.key = m.group_key
            WHERE g.key IN {_BUILT_IN}
            ORDER BY m.identity_id, g.position
        ) x
        WHERE i.id = x.identity_id
    """)
    op.execute(f"""
        INSERT INTO app_settings (key, value, updated_by)
        SELECT 'alerts', jsonb_object_agg(key, jsonb_build_object('popup', popup, 'sound', sound, 'send', send)), 'migration'
        FROM person_groups WHERE key IN {_BUILT_IN}
        HAVING count(*) > 0
        ON CONFLICT (key) DO UPDATE SET value = app_settings.value || EXCLUDED.value
    """)
    op.drop_table("identity_groups")
    op.drop_table("person_groups")

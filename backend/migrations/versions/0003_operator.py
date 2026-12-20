"""扩展用户角色，保留现有 MySQL ENUM 成员的编号。"""
from alembic import op
from sqlalchemy import text

revision = "0003_operator"
down_revision = "0002_monitor"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE users MODIFY role ENUM('admin','viewer','operator') NOT NULL")


def downgrade():
    # 降级前须停止账号写入。角色转换要由管理员另行决定，不能隐式提权或丢失身份。
    if op.get_bind().scalar(text("SELECT 1 FROM users WHERE role='operator' LIMIT 1")):
        raise RuntimeError("Cannot downgrade while operator accounts exist")
    op.execute("ALTER TABLE users MODIFY role ENUM('admin','viewer') NOT NULL")

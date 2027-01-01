import os
import uuid
import re
import pandas as pd
import hashlib
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename
from sqlalchemy.orm import joinedload
from sqlalchemy import or_, and_, text
from sqlalchemy.pool import NullPool
from datetime import datetime
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from io import BytesIO

base_dir = os.path.abspath(os.path.dirname(__file__))
app = Flask(__name__, template_folder=os.path.join(base_dir, 'templates'), static_folder=os.path.join(base_dir, 'static'))
app.config['SECRET_KEY'] = 'supersecretkey'
import os
db_url = os.environ.get('DATABASE_URL')
if db_url and db_url.startswith('postgres://'):
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url or 'sqlite:///shipping.db'

if db_url:
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'poolclass': NullPool,
        'connect_args': {
            'connect_timeout': 10,
            'sslmode': 'require'
        }
    }
upload_dir = '/tmp/uploads' if os.environ.get('VERCEL') else 'uploads'
app.config['UPLOAD_FOLDER'] = upload_dir
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.config['MAX_FORM_PARTS'] = 50000

try:
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
except Exception:
    pass

@app.template_filter('string_color')
def string_color(s):
    if not s:
        return 'hsl(0, 0%, 80%)'
    h = int(hashlib.md5(s.encode('utf-8')).hexdigest(), 16) % 360
    return f'hsl({h}, 70%, 85%)'

db = SQLAlchemy(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = 'يرجى تسجيل الدخول للوصول إلى هذه الصفحة'
login_manager.login_message_category = 'warning'

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default='admin')

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

class Company(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True)

class Courier(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    phone = db.Column(db.String(150))
    is_active = db.Column(db.Boolean, default=True)

class CourierSettlement(db.Model):
    __tablename__ = 'courier_settlement'
    id = db.Column(db.Integer, primary_key=True)
    courier_id = db.Column(db.Integer, db.ForeignKey('courier.id'), nullable=False)
    courier = db.relationship('Courier', backref=db.backref('settlements', lazy=True, order_by='CourierSettlement.settled_at.desc()'))
    settled_at = db.Column(db.DateTime, default=datetime.now)
    total_orders = db.Column(db.Integer, default=0)
    delivered_count = db.Column(db.Integer, default=0)
    returned_count = db.Column(db.Integer, default=0)
    total_cod = db.Column(db.Float, default=0.0)
    courier_commission = db.Column(db.Float, default=0.0)
    company_profit = db.Column(db.Float, default=0.0)
    transfers = db.Column(db.Float, default=0.0)
    net_cash = db.Column(db.Float, default=0.0)
    notes = db.Column(db.String(255), nullable=True)

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    tracking_number = db.Column(db.String(50), unique=True, nullable=False)
    client_name = db.Column(db.Text)
    phone = db.Column(db.Text)
    address = db.Column(db.Text)
    region = db.Column(db.Text)
    cod = db.Column(db.Float, default=0.0)
    shipping_fee = db.Column(db.Float, default=70.0)
    status = db.Column(db.String(50), default='مخزن')
    batch_id = db.Column(db.String(50))
    
    # New fields for accounting & partial delivery
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    content = db.Column(db.Text)
    collected_amount = db.Column(db.Float, nullable=True) # For partial delivery
    courier_fee = db.Column(db.Float, nullable=True) # Agreed courier fee
    courier_settled = db.Column(db.Boolean, default=False)
    company_settled = db.Column(db.Boolean, default=False)
    company_collected = db.Column(db.Boolean, default=False)
    profit_archived = db.Column(db.Boolean, default=False)
    is_copied = db.Column(db.Boolean, default=False)
    
    company_id = db.Column(db.Integer, db.ForeignKey('company.id'))
    company = db.relationship('Company', backref=db.backref('orders', lazy=True))
    
    courier_id = db.Column(db.Integer, db.ForeignKey('courier.id'))
    courier = db.relationship('Courier', backref=db.backref('orders', lazy=True))
    
    courier_settlement_id = db.Column(db.Integer, db.ForeignKey('courier_settlement.id'), nullable=True)
    courier_settlement = db.relationship('CourierSettlement', backref=db.backref('orders', lazy=True))

    company_settlement_id = db.Column(db.Integer, db.ForeignKey('company_settlement.id', ondelete='SET NULL'), nullable=True)


class CourierSettlementOrder(db.Model):
    __tablename__ = 'courier_settlement_order'
    id = db.Column(db.Integer, primary_key=True)
    settlement_id = db.Column(db.Integer, db.ForeignKey('courier_settlement.id', ondelete='CASCADE'), nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id', ondelete='CASCADE'), nullable=False)
    status = db.Column(db.String(50))
    collected_amount = db.Column(db.Float, default=0.0)
    courier_fee = db.Column(db.Float, default=0.0)
    shipping_fee = db.Column(db.Float, default=70.0)
    cod = db.Column(db.Float, default=0.0)

    settlement = db.relationship('CourierSettlement', backref=db.backref('settlement_items', lazy=True, cascade='all, delete-orphan'))
    order = db.relationship('Order', backref=db.backref('settlement_history', lazy=True, cascade='all, delete-orphan', passive_deletes=True))


class TreasuryTransaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.Float, default=0.0)
    method = db.Column(db.String(50)) # كاش or تحويل
    tx_type = db.Column(db.String(50)) # تحصيل_من_مندوب, صرف_لشركة, مصروفات, دفعة_مندوب
    entity_id = db.Column(db.Integer) # courier_id or company_id
    notes = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.now)


class CourierAccountTx(db.Model):
    """
    Running ledger for courier advance transfers/payments (+) and settlement usages / unpaid shortages (-).
    Sum > 0 => Courier has paid advance credit (تحويلات سابقة - subtracted from capital until settled).
    Sum < 0 => Courier owes remaining debt (مديونية على المندوب - added to capital until repaid).
    """
    __tablename__ = 'courier_account_tx'
    id = db.Column(db.Integer, primary_key=True)
    courier_id = db.Column(db.Integer, db.ForeignKey('courier.id', ondelete='CASCADE'), nullable=False)
    amount = db.Column(db.Float, default=0.0)
    method = db.Column(db.String(50), default='تحويل')
    tx_type = db.Column(db.String(50), default='دفعة_مندوب')
    settlement_id = db.Column(db.Integer, db.ForeignKey('courier_settlement.id', ondelete='SET NULL'), nullable=True)
    treasury_tx_id = db.Column(db.Integer, db.ForeignKey('treasury_transaction.id', ondelete='SET NULL'), nullable=True)
    notes = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    courier = db.relationship('Courier', backref=db.backref('account_txs', lazy=True, cascade='all, delete-orphan'))


class ProfitArchive(db.Model):
    """Stores closed monthly/cycle profit summaries when user clicks Reset Profit."""
    __tablename__ = 'profit_archive'
    id = db.Column(db.Integer, primary_key=True)
    period_label = db.Column(db.String(120), nullable=False)
    orders_count = db.Column(db.Integer, default=0)
    profit_amount = db.Column(db.Float, default=0.0)
    reset_at = db.Column(db.DateTime, default=datetime.now)
    notes = db.Column(db.String(255), nullable=True)


class CompanySettlement(db.Model):
    """Tracks closed merchant collection batches (delivered + partial) without touching treasury or company debt."""
    __tablename__ = 'company_settlement'
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey('company.id', ondelete='CASCADE'), nullable=False)
    settled_at = db.Column(db.DateTime, default=datetime.now)
    delivered_count = db.Column(db.Integer, default=0)
    partial_count = db.Column(db.Integer, default=0)
    pending_count = db.Column(db.Integer, default=0)
    total_cod = db.Column(db.Float, default=0.0)
    total_shipping = db.Column(db.Float, default=0.0)
    total_net = db.Column(db.Float, default=0.0)
    notes = db.Column(db.String(255), nullable=True)

    company = db.relationship('Company', backref=db.backref('collection_settlements', lazy=True, order_by='CompanySettlement.settled_at.desc()'))


class CompanySettlementOrder(db.Model):
    """Snapshot of delivered, partial, and pending orders included in a closed merchant collection sheet."""
    __tablename__ = 'company_settlement_order'
    id = db.Column(db.Integer, primary_key=True)
    settlement_id = db.Column(db.Integer, db.ForeignKey('company_settlement.id', ondelete='CASCADE'), nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id', ondelete='SET NULL'), nullable=True)
    section = db.Column(db.String(30), default='delivered')  # 'delivered', 'partial', 'pending'
    tracking_number = db.Column(db.String(50))
    client_name = db.Column(db.Text)
    phone = db.Column(db.Text)
    address = db.Column(db.Text)
    content = db.Column(db.Text)
    status = db.Column(db.String(120))
    cod = db.Column(db.Float, default=0.0)
    shipping_fee = db.Column(db.Float, default=0.0)
    collected_amount = db.Column(db.Float, nullable=True)
    net_amount = db.Column(db.Float, default=0.0)
    order_date = db.Column(db.String(30), nullable=True)

    settlement = db.relationship('CompanySettlement', backref=db.backref('items', lazy=True, cascade='all, delete-orphan'))

_ARABIC_TO_ENGLISH_DIGITS = str.maketrans(
    '٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹',
    '01234567890123456789'
)

def clean_phone_smart(val):
    """
    Cleans, normalizes, and extracts Egyptian/Arab phone numbers intelligently:
    - Converts Eastern Arabic (٠-٩) and Persian (۰-۹) numerals to ASCII (0-9).
    - Strips Excel float decimals (.0).
    - Splits multiple numbers separated by any delimiter (/ \\ | , ، ; ؛ _ newlines, words like او/أو/و/or/and/مع/بديل).
    - Distinguishes formatting dashes/spaces within a number from separators between two numbers.
    - Extracts glued Egyptian mobile numbers (e.g. 20-22 digits).
    - Strips Egypt country codes (+20, 0020, 20) and ensures missing leading zero on 10-digit mobiles.
    - Joins multiple distinct valid phone numbers with ' - '.
    """
    if val is None:
        return ''
    if isinstance(val, float):
        if pd.isna(val):
            return ''
        if val.is_integer():
            val = int(val)
        else:
            val = str(val).rstrip('0').rstrip('.')

    s = str(val).strip()
    if not s or s.lower() in ('nan', 'none', 'null'):
        return ''

    # 1. Translate Arabic/Persian digits to English ASCII digits
    s = s.translate(_ARABIC_TO_ENGLISH_DIGITS)

    # 2. Handle float string .0
    if s.endswith('.0'):
        s = s[:-2]

    # 3. Handle explicit word separators: أو, او, و, or, and, w, مع, بديل, اخر, آخر
    s = re.sub(r'(?i)([\d\s])(?:أو|او|\bو\b|or|and|\bw\b|مع|بديل|اخر|آخر)([\d\s])', r'\1 / \2', s)

    # 4. Handle standard symbol separators: / \ | , ، ; ؛ _ and newlines
    s = re.sub(r'[/\\|,،;؛_\r\n]+', ' / ', s)

    # 5. Handle dashes separating two numbers (either surrounded by spaces or between two digit sequences >= 7 digits)
    s = re.sub(r'\s+-\s+', ' / ', s)
    s = re.sub(r'(\d{7,})\s*-\s*(\d+)', r'\1 / \2', s)
    s = re.sub(r'(\d+)\s*-\s*(\d{7,})', r'\1 / \2', s)

    # 6. Handle spaces separating two complete phone numbers (e.g. 01012345678 01198765432)
    s = re.sub(r'(\d{9,11})\s+((?:01|1[0125]|\+20|0020)\d{7,})', r'\1 / \2', s)

    # 7. Split into potential phone number chunks
    raw_chunks = [c.strip() for c in s.split('/') if c.strip()]

    valid_phones = []

    for chunk in raw_chunks:
        # Extract all digits from chunk
        digits = re.sub(r'[^\d]', '', chunk)
        if not digits:
            continue

        # Check if chunk contains two glued Egyptian mobile numbers (>= 20 digits)
        sub_list = []
        if len(digits) >= 20:
            found_mobiles = re.findall(r'(?:0020|20)?(01[0125]\d{8})', digits)
            if len(found_mobiles) >= 2:
                sub_list = found_mobiles
            else:
                sub_list = [digits]
        else:
            sub_list = [digits]

        for d in sub_list:
            # Strip Egyptian country code
            if d.startswith('0020') and len(d) >= 14:
                d = d[4:]
            elif d.startswith('20') and len(d) in (12, 13) and d[2] in '12':
                d = d[2:]

            # Add missing leading 0 for 10-digit mobile numbers starting with 10, 11, 12, 15
            if len(d) == 10 and d.startswith(('10', '11', '12', '15')):
                d = '0' + d
            # Landlines missing leading 0 (e.g. Cairo 2... with 8 digits -> 02...)
            elif len(d) in (8, 9) and not d.startswith('0') and d.startswith(('2', '3')):
                d = '0' + d

            # Minimum 7 digits for a valid number
            if len(d) >= 7 and d not in valid_phones:
                valid_phones.append(d)

    if valid_phones:
        return ' - '.join(valid_phones)

    only_digits = re.sub(r'[^\d]', '', s)
    return only_digits if only_digits else s.strip()

with app.app_context():
    try:
        db.create_all()
        try:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN IF NOT EXISTS courier_settlement_id INTEGER;'))
            db.session.commit()
        except Exception:
            db.session.rollback()
            try:
                db.session.execute(text('ALTER TABLE "order" ADD COLUMN courier_settlement_id INTEGER;'))
                db.session.commit()
            except Exception:
                db.session.rollback()

        try:
            db.session.execute(text('''
                CREATE TABLE IF NOT EXISTS courier_settlement_order (
                    id SERIAL PRIMARY KEY,
                    settlement_id INTEGER NOT NULL REFERENCES courier_settlement(id) ON DELETE CASCADE,
                    order_id INTEGER NOT NULL REFERENCES "order"(id) ON DELETE CASCADE,
                    status VARCHAR(50),
                    collected_amount FLOAT DEFAULT 0.0,
                    courier_fee FLOAT DEFAULT 0.0,
                    shipping_fee FLOAT DEFAULT 70.0,
                    cod FLOAT DEFAULT 0.0
                );
            '''))
            db.session.execute(text('''
                CREATE TABLE IF NOT EXISTS courier_account_tx (
                    id SERIAL PRIMARY KEY,
                    courier_id INTEGER NOT NULL REFERENCES courier(id) ON DELETE CASCADE,
                    amount FLOAT DEFAULT 0.0,
                    method VARCHAR(50) DEFAULT 'تحويل',
                    tx_type VARCHAR(50) DEFAULT 'دفعة_مندوب',
                    settlement_id INTEGER REFERENCES courier_settlement(id) ON DELETE SET NULL,
                    treasury_tx_id INTEGER REFERENCES treasury_transaction(id) ON DELETE SET NULL,
                    notes VARCHAR(255),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            '''))
            db.session.execute(text('''
                CREATE TABLE IF NOT EXISTS profit_archive (
                    id SERIAL PRIMARY KEY,
                    period_label VARCHAR(120) NOT NULL,
                    orders_count INTEGER DEFAULT 0,
                    profit_amount FLOAT DEFAULT 0.0,
                    reset_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    notes VARCHAR(255)
                );
            '''))
            db.session.commit()
        except Exception:
            db.session.rollback()

        if db_url:
            try:
                db.session.execute(text('''
                    CREATE TABLE IF NOT EXISTS company_settlement (
                        id SERIAL PRIMARY KEY,
                        company_id INTEGER NOT NULL REFERENCES company(id) ON DELETE CASCADE,
                        settled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        delivered_count INTEGER DEFAULT 0,
                        partial_count INTEGER DEFAULT 0,
                        pending_count INTEGER DEFAULT 0,
                        total_cod DOUBLE PRECISION DEFAULT 0.0,
                        total_shipping DOUBLE PRECISION DEFAULT 0.0,
                        total_net DOUBLE PRECISION DEFAULT 0.0,
                        notes VARCHAR(255)
                    );
                '''))
                db.session.execute(text('''
                    CREATE TABLE IF NOT EXISTS company_settlement_order (
                        id SERIAL PRIMARY KEY,
                        settlement_id INTEGER NOT NULL REFERENCES company_settlement(id) ON DELETE CASCADE,
                        order_id INTEGER REFERENCES "order"(id) ON DELETE SET NULL,
                        section VARCHAR(30) DEFAULT 'delivered',
                        tracking_number VARCHAR(50),
                        client_name TEXT,
                        phone TEXT,
                        address TEXT,
                        content TEXT,
                        status VARCHAR(120),
                        cod DOUBLE PRECISION DEFAULT 0.0,
                        shipping_fee DOUBLE PRECISION DEFAULT 0.0,
                        collected_amount DOUBLE PRECISION,
                        net_amount DOUBLE PRECISION DEFAULT 0.0,
                        order_date VARCHAR(30)
                    );
                '''))
                db.session.execute(text('ALTER TABLE "order" ADD COLUMN IF NOT EXISTS profit_archived BOOLEAN DEFAULT FALSE;'))
                db.session.execute(text('ALTER TABLE "order" ADD COLUMN IF NOT EXISTS company_collected BOOLEAN DEFAULT FALSE;'))
                db.session.execute(text('ALTER TABLE "order" ADD COLUMN IF NOT EXISTS company_settlement_id INTEGER REFERENCES company_settlement(id) ON DELETE SET NULL;'))
                db.session.execute(text('ALTER TABLE courier ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;'))
                db.session.execute(text('ALTER TABLE company ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;'))
                db.session.commit()
            except Exception:
                db.session.rollback()
        else:
            for ddl in [
                'ALTER TABLE courier ADD COLUMN is_active BOOLEAN DEFAULT 1;',
                'ALTER TABLE company ADD COLUMN is_active BOOLEAN DEFAULT 1;',
                'ALTER TABLE "order" ADD COLUMN company_collected BOOLEAN DEFAULT 0;',
                'ALTER TABLE "order" ADD COLUMN company_settlement_id INTEGER;'
            ]:
                try:
                    db.session.execute(text(ddl))
                    db.session.commit()
                except Exception:
                    db.session.rollback()

        if not User.query.filter_by(username='admin').first():
            hashed = generate_password_hash('admin123')
            default_admin = User(username='admin', password_hash=hashed, role='admin')
            db.session.add(default_admin)
            db.session.commit()
        Order.query.filter_by(status='مرتجع بشحن').update({'status': 'مرتجع'})
        db.session.commit()
    except Exception:
        pass

@app.route('/health')
def health_check():
    return {'status': 'healthy'}, 200

@app.errorhandler(500)
def server_error(e):
    import traceback
    return f"500 Internal Error:\n{traceback.format_exc()}", 500, {'Content-Type': 'text/plain; charset=utf-8'}

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            flash('تم تسجيل الدخول بنجاح!', 'success')
            return redirect(url_for('index'))
        flash('اسم المستخدم أو كلمة المرور غير صحيحة', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('تم تسجيل الخروج', 'info')
    return redirect(url_for('login'))

def _calc_order_shipping_profit(status, shipping_fee, courier_fee, collected_amount):
    """Single source of truth for net shipping profit of a single courier-settled order."""
    ship = shipping_fee or 0.0
    fee = courier_fee or 0.0
    if status in ('تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي'):
        return ship - fee
    if status in ('مرتجع', 'مرتجع شركة') and collected_amount is not None and collected_amount > 0:
        return min(collected_amount, ship) - fee
    return 0.0


def get_company_profit_data():
    """
    Calculate collected net shipping profit strictly from unarchived settled orders
    (courier_settled == True and profit_archived is False/None) PLUS any banked profit
    preserved from deleted unarchived orders ('ربح_أوردر_محذوف').
    Returns (company_profit, total_earned, total_profit_resets, profit_orders_count, profit_archives).
    """
    active_settled = db.session.query(
        Order.status,
        Order.shipping_fee,
        Order.courier_fee,
        Order.collected_amount
    ).filter(
        Order.courier_settled == True,
        or_(Order.profit_archived == False, Order.profit_archived.is_(None)),
        or_(
            Order.status.in_(['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']),
            and_(Order.status.in_(['مرتجع', 'مرتجع شركة']), Order.collected_amount > 0)
        )
    ).all()

    total_earned = 0.0
    for st, ship_v, fee_v, coll_v in active_settled:
        total_earned += _calc_order_shipping_profit(st, ship_v, fee_v, coll_v)

    # Include banked profit from settled orders deleted during the current cycle (never lost on cleanup!)
    banked_rows = db.session.query(
        TreasuryTransaction.amount,
        TreasuryTransaction.entity_id
    ).filter_by(tx_type='ربح_أوردر_محذوف').all()
    banked_profit = sum(float(a or 0.0) for a, _ in banked_rows)
    banked_count = sum(int(cnt or 0) for _, cnt in banked_rows)
    total_earned += banked_profit

    try:
        profit_archives = ProfitArchive.query.order_by(ProfitArchive.reset_at.desc(), ProfitArchive.id.desc()).all()
    except Exception:
        db.session.rollback()
        profit_archives = []

    # Before the first ProfitArchive reset, preserve legacy تصفير_أرباح offset so existing displayed profit stays exact.
    # Once a ProfitArchive reset is performed, all prior orders & banked rows are archived so current cycle starts clean at 0.
    if not profit_archives:
        total_profit_resets = db.session.query(
            db.func.sum(TreasuryTransaction.amount)
        ).filter_by(tx_type='تصفير_أرباح').scalar() or 0.0
    else:
        total_profit_resets = 0.0

    company_profit = max(0.0, total_earned - total_profit_resets)
    return round(company_profit, 2), round(total_earned, 2), round(total_profit_resets, 2), len(active_settled) + banked_count, profit_archives

def get_companies_overall_debt():
    all_settled_orders = db.session.query(
        db.func.sum(Order.collected_amount - Order.shipping_fee)
    ).filter(Order.company_settled == True, Order.company_id.isnot(None)).scalar() or 0.0

    manual_credits = db.session.query(
        db.func.sum(TreasuryTransaction.amount)
    ).filter_by(tx_type='إضافة_رصيد_لشركة').scalar() or 0.0

    manual_debits = db.session.query(
        db.func.sum(TreasuryTransaction.amount)
    ).filter_by(tx_type='خصم_رصيد_من_شركة').scalar() or 0.0

    payouts = abs(db.session.query(
        db.func.sum(TreasuryTransaction.amount)
    ).filter_by(tx_type='صرف_لشركة').scalar() or 0.0)

    collections = db.session.query(
        db.func.sum(TreasuryTransaction.amount)
    ).filter_by(tx_type='تحصيل_من_شركة').scalar() or 0.0

    total_owed = all_settled_orders + manual_credits - manual_debits
    net_paid = payouts - collections
    return total_owed - net_paid


def get_courier_balance(courier_id):
    if not courier_id:
        return 0.0
    try:
        val = db.session.query(db.func.sum(CourierAccountTx.amount)).filter_by(courier_id=courier_id).scalar()
        return round(float(val or 0.0), 2)
    except Exception:
        db.session.rollback()
        return 0.0


def get_courier_balances_summary():
    """
    Returns (total_courier_advances, total_courier_debts, advance_list, debt_list)
    - total_courier_advances: sum of positive courier balances (تحويلات سابقة - subtracted from capital)
    - total_courier_debts: sum of abs(negative courier balances) (مديونيات على المناديب - added to capital)
    """
    try:
        rows = db.session.query(
            Courier.id,
            Courier.name,
            db.func.sum(CourierAccountTx.amount)
        ).join(CourierAccountTx, Courier.id == CourierAccountTx.courier_id)\
         .group_by(Courier.id, Courier.name).all()
    except Exception:
        db.session.rollback()
        return 0.0, 0.0, [], []

    total_advances = 0.0
    total_debts = 0.0
    advance_list = []
    debt_list = []
    for cid, cname, bal in rows:
        b = round(float(bal or 0.0), 2)
        if b > 0.005:
            total_advances += b
            advance_list.append({'id': cid, 'name': cname, 'amount': b})
        elif b < -0.005:
            debt_amt = abs(b)
            total_debts += debt_amt
            debt_list.append({'id': cid, 'name': cname, 'amount': debt_amt})
    advance_list.sort(key=lambda x: x['amount'], reverse=True)
    debt_list.sort(key=lambda x: x['amount'], reverse=True)
    return round(total_advances, 2), round(total_debts, 2), advance_list, debt_list

def _parse_multi_param(args_source, *keys):
    items = []
    for key in keys:
        for raw in args_source.getlist(key):
            if raw:
                for part in str(raw).split(','):
                    part = part.strip()
                    if part and part not in items:
                        items.append(part)
        if items:
            break
    return items


def _refused_shipping_condition():
    return and_(
        Order.status.in_(['مرتجع', 'مرتجع شركة', 'مرتجع بشحن', 'رفض الشحن']),
        Order.collected_amount == 0,
        Order.cod > 0,
        Order.shipping_fee > 0
    )


def _apply_order_filters(query, args_source, exclude=None, precomputed_duplicate_phones=None):
    excluded = set(exclude or ())
    search_query = (args_source.get('search') or '').strip()
    selected_companies = [] if 'company' in excluded else _parse_multi_param(args_source, 'company_id', 'company')
    selected_couriers = [] if 'courier' in excluded else _parse_multi_param(args_source, 'courier_id', 'courier')
    selected_regions = [] if 'region' in excluded else _parse_multi_param(args_source, 'region')
    selected_statuses = [] if 'status' in excluded else _parse_multi_param(args_source, 'status')
    selected_dates = [] if 'date' in excluded else _parse_multi_param(args_source, 'order_date')
    selected_prices = [] if 'price' in excluded else _parse_multi_param(args_source, 'cod_price')
    filter_duplicates = (args_source.get('duplicates') or '').strip()
    filter_refused_shipping = (args_source.get('refused_shipping') or '').strip()
    filter_date_from = '' if 'date' in excluded else (args_source.get('date_from') or '').strip()
    filter_date_to = '' if 'date' in excluded else (args_source.get('date_to') or '').strip()

    duplicate_phones = set()
    if filter_duplicates == '1':
        if precomputed_duplicate_phones is not None:
            duplicate_phones = precomputed_duplicate_phones
        else:
            duplicate_phones_query = db.session.query(Order.phone).group_by(Order.phone).having(db.func.count(Order.id) > 1).all()
            duplicate_phones = set([r[0] for r in duplicate_phones_query if r[0]])
        if duplicate_phones:
            query = query.filter(Order.phone.in_(list(duplicate_phones)))
        else:
            query = query.filter(Order.id == -1)

    if search_query:
        clean_search = search_query.strip()
        eng_search = clean_search.translate(_ARABIC_TO_ENGLISH_DIGITS)
        query = query.filter(or_(
            Order.tracking_number.ilike(f'%{clean_search}%'),
            Order.tracking_number.ilike(f'%{eng_search}%'),
            Order.client_name.ilike(f'%{clean_search}%'),
            Order.client_name.ilike(f'%{eng_search}%'),
            Order.phone.ilike(f'%{clean_search}%'),
            Order.phone.ilike(f'%{eng_search}%'),
            Order.address.ilike(f'%{clean_search}%'),
            Order.content.ilike(f'%{clean_search}%'),
            Order.batch_id == clean_search,
            Order.batch_id == eng_search
        ))

    if filter_refused_shipping == '1':
        query = query.filter(_refused_shipping_condition())

    if selected_prices:
        price_vals = []
        for p_str in selected_prices:
            try:
                price_vals.append(float(p_str))
            except ValueError:
                pass
        if price_vals:
            query = query.filter(Order.cod.in_(price_vals))

    if selected_dates:
        date_conds = []
        for d_str in selected_dates:
            try:
                d_start = datetime.strptime(d_str, '%Y-%m-%d')
                d_end = d_start.replace(hour=23, minute=59, second=59, microsecond=999999)
                date_conds.append(and_(Order.created_at >= d_start, Order.created_at <= d_end))
            except ValueError:
                pass
        if date_conds:
            query = query.filter(or_(*date_conds))

    if filter_date_from:
        try:
            dt_from = datetime.strptime(filter_date_from, '%Y-%m-%d')
            query = query.filter(Order.created_at >= dt_from)
        except ValueError:
            pass
    if filter_date_to:
        try:
            dt_to = datetime.strptime(filter_date_to, '%Y-%m-%d').replace(hour=23, minute=59, second=59, microsecond=999999)
            query = query.filter(Order.created_at <= dt_to)
        except ValueError:
            pass

    if selected_companies:
        comp_conds = []
        c_ids = []
        c_names = []
        for c in selected_companies:
            if c == 'none':
                comp_conds.append(Order.company_id.is_(None))
            elif c == 'all':
                comp_conds.append(Order.company_id.isnot(None))
            elif str(c).isdigit():
                c_ids.append(int(c))
            else:
                c_names.append(c)
        if c_ids:
            comp_conds.append(Order.company_id.in_(c_ids))
        if c_names:
            comp_conds.append(Order.company.has(Company.name.in_(c_names)))
        if comp_conds:
            query = query.filter(or_(*comp_conds))

    if selected_couriers:
        cour_conds = []
        cr_ids = []
        cr_names = []
        for c in selected_couriers:
            if c == 'none':
                cour_conds.append(Order.courier_id.is_(None))
            elif c == 'all':
                cour_conds.append(Order.courier_id.isnot(None))
            elif str(c).isdigit():
                cr_ids.append(int(c))
            else:
                cr_names.append(c)
        if cr_ids:
            cour_conds.append(Order.courier_id.in_(cr_ids))
        if cr_names:
            cour_conds.append(Order.courier.has(Courier.name.in_(cr_names)))
        if cour_conds:
            query = query.filter(or_(*cour_conds))

    if selected_regions:
        reg_conds = []
        reg_names = []
        for r in selected_regions:
            if r == 'none':
                reg_conds.append(or_(Order.region.is_(None), Order.region == '', Order.region == 'غير محدد'))
            elif r == 'all':
                reg_conds.append(and_(Order.region.isnot(None), Order.region != '', Order.region != 'غير محدد'))
            else:
                reg_names.append(r)
        if reg_names:
            reg_conds.append(Order.region.in_(reg_names))
        if reg_conds:
            query = query.filter(or_(*reg_conds))

    if 'status' not in excluded:
        if selected_statuses:
            if 'all_inclusive' not in selected_statuses:
                st_conds = []
                st_names = []
                for s in selected_statuses:
                    if s == 'none':
                        st_conds.append(or_(Order.status.is_(None), Order.status == ''))
                    elif s == 'all_returns':
                        st_conds.append(Order.status.in_(['مرتجع', 'تسليم جزئي / مرتجع', 'مرتجع بشحن']))
                    elif s == 'refused_shipping':
                        st_conds.append(_refused_shipping_condition())
                    elif s == 'delivered_uncollected':
                        st_conds.append(and_(
                            Order.status.in_(['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']),
                            or_(Order.company_collected == False, Order.company_collected.is_(None))
                        ))
                    elif s == 'company_collected':
                        st_conds.append(Order.company_collected == True)
                    elif s == 'مرتجع شركة':
                        st_names.extend(['مرتجع شركة', 'مرتجع شركة جزئي'])
                    else:
                        st_names.append(s)
                if st_names:
                    st_conds.append(Order.status.in_(st_names))
                if st_conds:
                    query = query.filter(or_(*st_conds))
        else:
            if not search_query:
                query = query.filter(or_(~Order.status.in_(['مرتجع شركة', 'مرتجع شركة جزئي', 'تم التوصيل']), Order.status.is_(None)))

    return query, duplicate_phones


@app.route('/')
@login_required
def index():
    # Active tab and scan state
    scanned_tracking = request.args.get('scanned', None)
    search_query = request.args.get('search', '').strip()
    
    # Support multi-select (lists) and single-value / comma-separated query params
    selected_companies = _parse_multi_param(request.args, 'company_id', 'company')
    selected_couriers = _parse_multi_param(request.args, 'courier_id', 'courier')
    selected_regions = _parse_multi_param(request.args, 'region')
    selected_statuses = _parse_multi_param(request.args, 'status')
    selected_dates = _parse_multi_param(request.args, 'order_date')
    selected_prices = _parse_multi_param(request.args, 'cod_price')
        
    filter_duplicates = request.args.get('duplicates', '')
    filter_refused_shipping = request.args.get('refused_shipping', '')
    filter_date_from = request.args.get('date_from', '').strip()
    filter_date_to = request.args.get('date_to', '').strip()
    
    filter_company = selected_companies[0] if len(selected_companies) == 1 else (','.join(selected_companies) if selected_companies else '')
    filter_status = selected_statuses[0] if len(selected_statuses) == 1 else (','.join(selected_statuses) if selected_statuses else '')
    filter_courier = selected_couriers[0] if len(selected_couriers) == 1 else (','.join(selected_couriers) if selected_couriers else '')
    filter_region = selected_regions[0] if len(selected_regions) == 1 else (','.join(selected_regions) if selected_regions else '')
    filter_date = selected_dates[0] if len(selected_dates) == 1 else (','.join(selected_dates) if selected_dates else '')
    filter_price = selected_prices[0] if len(selected_prices) == 1 else (','.join(selected_prices) if selected_prices else '')
    
    req_tab = request.args.get('tab', 'orders')
    if (search_query or selected_companies or selected_statuses or selected_couriers or 
        selected_regions or selected_dates or selected_prices or filter_duplicates == '1' or filter_refused_shipping == '1' or filter_date_from or 
        filter_date_to or scanned_tracking):
        active_tab = 'orders'
    else:
        active_tab = req_tab

    # 1. Fetch dashboard stats for all standard page loads (skip only for AJAX infinite scroll)
    is_ajax_scroll = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not is_ajax_scroll:
        metrics = db.session.query(
            Order.status,
            db.func.count(Order.id),
            db.func.sum(Order.cod),
            db.func.sum(Order.shipping_fee),
            db.func.sum(Order.collected_amount)
        ).group_by(Order.status).all()
        
        status_dict = {}
        total_orders = 0
        full_goods = 0.0
        partial_goods = 0.0
        
        for st, count, cod_sum, shipping_sum, collected_sum in metrics:
            cnt = count or 0
            cod_s = cod_sum or 0.0
            ship_s = shipping_sum or 0.0
            coll_s = collected_sum or 0.0
            
            status_dict[st] = cnt
            total_orders += cnt
            
            if st not in ['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة', 'مرتجع شركة جزئي']:
                full_goods += (cod_s - ship_s)
            if st == 'تسليم جزئي / مرتجع':
                partial_goods += (cod_s - coll_s)
                
        company_profit, profit_total_earned, profit_total_resets, profit_orders_count, profit_archives = get_company_profit_data()

        total_goods = full_goods + partial_goods
        new_in_warehouse = status_dict.get('مخزن', 0)
        postponed = status_dict.get('مؤجل', 0)
        returned = status_dict.get('مرتجع', 0) + status_dict.get('تسليم جزئي / مرتجع', 0) + status_dict.get('مرتجع بشحن', 0)
        returned_company = status_dict.get('مرتجع شركة', 0) + status_dict.get('مرتجع شركة جزئي', 0)
        with_courier = status_dict.get('مع المندوب', 0)

        # Dynamic list of companies with active work + their return counts & net amounts (user picks up to 2 on Dashboard)
        active_work_comp_ids = [
            r[0] for r in db.session.query(Order.company_id).filter(
                Order.company_id.isnot(None),
                or_(~Order.status.in_(['مرتجع شركة', 'مرتجع شركة جزئي', 'تم التوصيل']), Order.status.is_(None))
            ).distinct().all()
        ]
        return_card_companies = []
        if active_work_comp_ids:
            ret_net_expr = db.case(
                (Order.status == 'تسليم جزئي / مرتجع', db.func.coalesce(Order.cod, 0.0) - db.func.coalesce(Order.collected_amount, 0.0)),
                else_=db.func.coalesce(Order.cod, 0.0) - db.func.coalesce(Order.shipping_fee, 0.0)
            )
            ret_rows = db.session.query(
                Order.company_id,
                db.func.count(Order.id),
                db.func.sum(ret_net_expr)
            ).filter(
                Order.company_id.in_(active_work_comp_ids),
                Order.status.in_(['مرتجع', 'تسليم جزئي / مرتجع', 'مرتجع بشحن'])
            ).group_by(Order.company_id).all()
            ret_map = {cid: (int(cnt or 0), round(float(nv or 0.0), 2)) for cid, cnt, nv in ret_rows}

            active_comps = Company.query.filter(Company.id.in_(active_work_comp_ids)).order_by(Company.name).all()
            for c in active_comps:
                cnt, nv = ret_map.get(c.id, (0, 0.0))
                return_card_companies.append({
                    'id': c.id,
                    'name': c.name,
                    'count': cnt,
                    'net': nv
                })
            # Sort companies with returns first (highest count first), then alphabetically
            return_card_companies.sort(key=lambda x: (-x['count'], x['name']))
        
        treasury_sums = db.session.query(TreasuryTransaction.method, db.func.sum(TreasuryTransaction.amount)).group_by(TreasuryTransaction.method).all()
        treasury_dict = dict(treasury_sums)
        treasury_cash = treasury_dict.get('كاش', 0.0)
        treasury_transfer = treasury_dict.get('تحويل', 0.0)
        total_companies_debt = get_companies_overall_debt()
        total_courier_advances, total_courier_debts, courier_advance_list, courier_debt_list = get_courier_balances_summary()
        total_capital = (treasury_cash + treasury_transfer + total_goods + total_courier_debts) - total_companies_debt - total_courier_advances
        
        active_couriers = Courier.query.filter(or_(Courier.is_active == True, Courier.is_active.is_(None))).count()
        
        region_stats = []
        company_stats = []
        
        deposit_history = TreasuryTransaction.query.filter(
            TreasuryTransaction.tx_type.in_(['إيداع_يدوي', 'مصروفات', 'سحب_محفظة', 'تصفير_أرباح', 'صرف_لشركة', 'تحصيل_من_شركة', 'دفعة_مندوب'])
        ).order_by(TreasuryTransaction.created_at.desc()).limit(250).all()

        deposit_dates = []
        seen_dep_dates = set()
        dep_comp_ids = set()
        dep_cour_ids = set()
        for tx in deposit_history:
            if tx.created_at:
                d_str = tx.created_at.strftime('%Y-%m-%d')
                if d_str not in seen_dep_dates:
                    seen_dep_dates.add(d_str)
                    deposit_dates.append(d_str)
            if tx.entity_id:
                if tx.tx_type in ('صرف_لشركة', 'تحصيل_من_شركة'):
                    dep_comp_ids.add(tx.entity_id)
                elif tx.tx_type == 'دفعة_مندوب':
                    dep_cour_ids.add(tx.entity_id)
        deposit_company_map = {c.id: c.name for c in Company.query.filter(Company.id.in_(dep_comp_ids)).all()} if dep_comp_ids else {}
        deposit_courier_map = {c.id: c.name for c in Courier.query.filter(Courier.id.in_(dep_cour_ids)).all()} if dep_cour_ids else {}
    else:
        total_orders = 0
        total_goods = 0.0
        total_companies_debt = 0.0
        total_courier_advances = 0.0
        total_courier_debts = 0.0
        courier_advance_list = []
        courier_debt_list = []
        total_capital = 0.0
        treasury_cash = 0.0
        treasury_transfer = 0.0
        company_profit = 0.0
        profit_orders_count = 0
        profit_archives = []
        profit_total_earned = 0.0
        profit_total_resets = 0.0
        active_couriers = 0
        new_in_warehouse = 0
        postponed = 0
        returned = 0
        returned_company = 0
        with_courier = 0
        partial_goods = 0.0
        region_stats = []
        company_stats = []
        deposit_history = []
        deposit_dates = []
        deposit_company_map = {}
        deposit_courier_map = {}
        return_card_companies = []

    # Orders & Search & Filters
    query = Order.query.options(joinedload(Order.company), joinedload(Order.courier))
    query, duplicate_phones = _apply_order_filters(query, request.args)
        
    # Get aggregates efficiently from DB in 1 single fast query
    cod_expr = db.case(
        (Order.status.in_(['تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']), db.func.coalesce(Order.cod, 0.0) - db.func.coalesce(Order.collected_amount, 0.0)),
        else_=db.func.coalesce(Order.cod, 0.0)
    )
    net_expr = db.case(
        (Order.status.in_(['تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']), db.func.coalesce(Order.cod, 0.0) - db.func.coalesce(Order.collected_amount, 0.0)),
        else_=db.func.coalesce(Order.cod, 0.0) - db.func.coalesce(Order.shipping_fee, 0.0)
    )
    agg = query.with_entities(
        db.func.count(Order.id),
        db.func.sum(cod_expr),
        db.func.sum(Order.shipping_fee),
        db.func.sum(net_expr)
    ).first()
    
    filtered_orders_count = agg[0] or 0
    filtered_cod = agg[1] or 0.0
    filtered_shipping = agg[2] or 0.0
    filtered_net = agg[3] or 0.0
    
    # Pagination: default 500 orders so full company lists load instantly and select all works across all 200+ orders
    per_page = request.args.get('per_page', 500, type=int)
    page = request.args.get('page', 1, type=int)
    pagination = query.order_by(Order.id.desc()).paginate(page=page, per_page=per_page, error_out=False, count=False)
    pagination.total = filtered_orders_count
    all_orders = pagination.items
    
    # Check duplicate phones ONLY in memory for current page orders (0 database queries)
    from collections import Counter
    if filter_duplicates != '1' and all_orders:
        phone_counts = Counter(o.phone for o in all_orders if o.phone)
        duplicate_phones = {p for p, c in phone_counts.items() if c > 1}
    elif filter_duplicates != '1':
        duplicate_phones = set()

    # Couriers & Companies for Modals
    couriers = Courier.query.filter(or_(Courier.is_active == True, Courier.is_active.is_(None))).order_by(Courier.name).all()
    companies = Company.query.filter(or_(Company.is_active == True, Company.is_active.is_(None))).order_by(Company.name).all()
    
    # Canonical statuses for modals and forms
    all_statuses = ['مخزن', 'مع المندوب', 'تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع', 'مرتجع شركة', 'مرتجع شركة جزئي', 'مؤجل']
    statuses = all_statuses
    
    # All registered regions in DB (for datalists in modals)
    regions = [r[0] for r in db.session.query(Order.region).filter(and_(Order.region.isnot(None), Order.region != '', Order.region != 'غير محدد')).distinct().all()]

    # Cross-filtered facet counts: each filter dropdown applies ALL other active filters (excluding itself)
    # so every number inside parentheses matches the exact orders you will get when selecting it.
    dup_phones_cache = duplicate_phones if filter_duplicates == '1' else None

    # 1. Cross-filtered Regions (all filters EXCEPT region)
    active_regions_q, _ = _apply_order_filters(
        db.session.query(Order.region, db.func.count(Order.id)),
        request.args,
        exclude={'region'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    reg_rows = active_regions_q.group_by(Order.region).all()
    region_none_count = 0
    reg_counts_map = {}
    for r_val, r_cnt in reg_rows:
        cnt = int(r_cnt or 0)
        if cnt <= 0:
            continue
        if r_val is None or r_val == '' or r_val == 'غير محدد':
            region_none_count += cnt
        else:
            reg_counts_map[r_val] = reg_counts_map.get(r_val, 0) + cnt
    filter_regions = [{'name': name, 'count': cnt} for name, cnt in sorted(reg_counts_map.items(), key=lambda x: x[0])]
    for sel_r in selected_regions:
        if sel_r not in ['all', 'none'] and not any(r['name'] == sel_r for r in filter_regions):
            filter_regions.append({'name': sel_r, 'count': 0})

    # 2. Cross-filtered Couriers (all filters EXCEPT courier)
    active_couriers_q, _ = _apply_order_filters(
        db.session.query(Order.courier_id, Courier.name, db.func.count(Order.id)).outerjoin(Courier, Order.courier_id == Courier.id),
        request.args,
        exclude={'courier'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    cour_rows = active_couriers_q.group_by(Order.courier_id, Courier.name).all()
    courier_none_count = 0
    filter_couriers = []
    for c_id, c_name, c_cnt in cour_rows:
        cnt = int(c_cnt or 0)
        if cnt <= 0:
            continue
        if c_id is None:
            courier_none_count += cnt
        else:
            filter_couriers.append({'id': c_id, 'name': c_name or '', 'count': cnt})
    filter_couriers.sort(key=lambda x: x['name'])
    for sel_c in selected_couriers:
        if sel_c not in ['all', 'none'] and not any(str(c['id']) == str(sel_c) for c in filter_couriers):
            selected_c = db.session.get(Courier, int(sel_c)) if str(sel_c).isdigit() else None
            if selected_c:
                filter_couriers.append({'id': selected_c.id, 'name': selected_c.name, 'count': 0})

    # 3. Cross-filtered Companies (all filters EXCEPT company)
    active_companies_q, _ = _apply_order_filters(
        db.session.query(Order.company_id, Company.name, db.func.count(Order.id)).outerjoin(Company, Order.company_id == Company.id),
        request.args,
        exclude={'company'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    comp_rows = active_companies_q.group_by(Order.company_id, Company.name).all()
    company_none_count = 0
    filter_companies = []
    for comp_id, comp_name, comp_cnt in comp_rows:
        cnt = int(comp_cnt or 0)
        if cnt <= 0:
            continue
        if comp_id is None:
            company_none_count += cnt
        else:
            filter_companies.append({'id': comp_id, 'name': comp_name or '', 'count': cnt})
    filter_companies.sort(key=lambda x: x['name'])
    for sel_comp in selected_companies:
        if sel_comp not in ['all', 'none'] and not any(str(comp['id']) == str(sel_comp) for comp in filter_companies):
            selected_comp = db.session.get(Company, int(sel_comp)) if str(sel_comp).isdigit() else None
            if selected_comp:
                filter_companies.append({'id': selected_comp.id, 'name': selected_comp.name, 'count': 0})

    # 4. Cross-filtered Statuses (all filters EXCEPT status)
    active_statuses_q, _ = _apply_order_filters(
        db.session.query(Order.status, Order.company_collected, db.func.count(Order.id)),
        request.args,
        exclude={'status'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    st_rows = active_statuses_q.group_by(Order.status, Order.company_collected).all()
    status_none_count = 0
    status_all_returns_count = 0
    status_all_inclusive_count = 0
    status_delivered_uncollected_count = 0
    status_company_collected_count = 0
    named_status_map = {}
    for st_val, st_coll, st_cnt in st_rows:
        cnt = int(st_cnt or 0)
        if cnt <= 0:
            continue
        status_all_inclusive_count += cnt
        if st_coll:
            status_company_collected_count += cnt
        if st_val in ('تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي') and not st_coll:
            status_delivered_uncollected_count += cnt
        if st_val in ('مرتجع', 'تسليم جزئي / مرتجع', 'مرتجع بشحن'):
            status_all_returns_count += cnt
        if st_val is None or st_val == '':
            status_none_count += cnt
        else:
            # Merge 'مرتجع شركة جزئي' into 'مرتجع شركة' in the Status filter dropdown
            display_st = 'مرتجع شركة' if st_val == 'مرتجع شركة جزئي' else st_val
            named_status_map[display_st] = named_status_map.get(display_st, 0) + cnt
    status_order_map = {'مخزن': 1, 'مع المندوب': 2, 'تم التوصيل': 3, 'تسليم جزئي / مرتجع': 4, 'مرتجع': 5, 'مرتجع شركة': 6, 'مؤجل': 7}
    filter_statuses = [
        {'name': st_k, 'count': st_v}
        for st_k, st_v in sorted(named_status_map.items(), key=lambda x: status_order_map.get(x[0], 99))
    ]
    for sel_s in selected_statuses:
        if sel_s not in ['all_returns', 'all_inclusive', 'none', 'refused_shipping', 'delivered_uncollected', 'company_collected', 'مرتجع شركة جزئي'] and not any(s['name'] == sel_s for s in filter_statuses):
            filter_statuses.append({'name': sel_s, 'count': 0})

    # 5. Cross-filtered Dates (all filters EXCEPT date)
    active_dates_q, _ = _apply_order_filters(
        db.session.query(db.func.date(Order.created_at), db.func.count(Order.id)).filter(Order.created_at.isnot(None)),
        request.args,
        exclude={'date'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    filter_dates = [
        {'date': str(d[0]), 'count': int(d[1] or 0)}
        for d in active_dates_q.group_by(db.func.date(Order.created_at))
            .having(db.func.count(Order.id) > 0)
            .order_by(db.func.date(Order.created_at).desc()).all()
        if d[0]
    ]
    for sel_d in selected_dates:
        if not any(d['date'] == sel_d for d in filter_dates):
            filter_dates.append({'date': sel_d, 'count': 0})

    # 6. Cross-filtered Prices / COD (all filters EXCEPT price)
    active_prices_q, _ = _apply_order_filters(
        db.session.query(Order.cod, db.func.count(Order.id)).filter(Order.cod.isnot(None)),
        request.args,
        exclude={'price'},
        precomputed_duplicate_phones=dup_phones_cache
    )
    price_map = {}
    for p_val, p_cnt in active_prices_q.group_by(Order.cod).having(db.func.count(Order.id) > 0).order_by(Order.cod.asc()).all():
        f_val = float(p_val)
        val_str = str(int(f_val)) if f_val.is_integer() else str(round(f_val, 2))
        price_map[val_str] = price_map.get(val_str, 0) + int(p_cnt or 0)
    filter_prices = [{'value': k, 'count': v} for k, v in sorted(price_map.items(), key=lambda x: float(x[0]))]
    norm_selected_prices = []
    for sel_p in selected_prices:
        try:
            fp = float(sel_p)
            norm_p = str(int(fp)) if fp.is_integer() else str(round(fp, 2))
        except ValueError:
            norm_p = sel_p
        if norm_p not in norm_selected_prices:
            norm_selected_prices.append(norm_p)
        if not any(p['value'] == norm_p for p in filter_prices):
            filter_prices.append({'value': norm_p, 'count': 0})
    selected_prices = norm_selected_prices
    
    # Scanned order logic
    scanned_orders = []
    if scanned_tracking:
        scanned_orders = Order.query.filter(or_(
            Order.tracking_number == scanned_tracking,
            Order.phone.contains(scanned_tracking),
            Order.client_name.contains(scanned_tracking)
        )).order_by(Order.id.desc()).all()
        
        if not scanned_orders:
            flash('لا يوجد أوردر مطابق للبحث!', 'danger')
    
    # Compute automatic uncollected delivery alert banner when a single company is filtered in Orders tab
    selected_company_uncollected = None
    if len(selected_companies) == 1 and str(selected_companies[0]).isdigit():
        sc_id = int(selected_companies[0])
        sc_obj = db.session.get(Company, sc_id)
        if sc_obj:
            del_o, par_o, pen_o = _get_company_collection_buckets(sc_id)
            if del_o or par_o:
                del_r = [_format_collection_order_row(o, 'delivered') for o in del_o]
                par_r = [_format_collection_order_row(o, 'partial') for o in par_o]
                ret_cnt = sum(1 for o in pen_o if (o.status or '') in ('مرتجع', 'مرتجع بشحن'))
                in_prog_cnt = len(pen_o) - ret_cnt
                selected_company_uncollected = {
                    'company_id': sc_obj.id,
                    'company_name': sc_obj.name,
                    'delivered_count': len(del_r),
                    'partial_count': len(par_r),
                    'total_count': len(del_r) + len(par_r),
                    'total_net': round(sum(r['net_amount'] for r in del_r) + sum(r['net_amount'] for r in par_r), 2),
                    'pending_count': in_prog_cnt,
                    'returned_count': ret_cnt
                }

    return render_template('index.html', 
                           selected_company_uncollected=selected_company_uncollected,
                           total_orders=total_orders, 
                           total_goods=total_goods,
                           total_capital=total_capital,
                           total_companies_debt=total_companies_debt,
                           total_courier_advances=total_courier_advances,
                           total_courier_debts=total_courier_debts,
                           courier_advance_list=courier_advance_list,
                           courier_debt_list=courier_debt_list,
                           treasury_cash=treasury_cash,
                           treasury_transfer=treasury_transfer,
                           company_profit=company_profit,
                           profit_orders_count=profit_orders_count,
                           profit_archives=profit_archives,
                           profit_total_earned=profit_total_earned,
                           profit_total_resets=profit_total_resets,
                           active_couriers=active_couriers,
                           new_in_warehouse=new_in_warehouse,
                           postponed=postponed,
                           returned=returned,
                           return_card_companies=return_card_companies,
                           returned_company=returned_company,
                           with_courier=with_courier,
                           orders=all_orders,
                           pagination=pagination,
                           search_query=search_query,
                           filter_company=filter_company,
                           filter_status=filter_status,
                           filter_courier=filter_courier,
                           filter_region=filter_region,
                           filter_duplicates=filter_duplicates,
                           selected_companies=selected_companies,
                           selected_statuses=selected_statuses,
                           selected_couriers=selected_couriers,
                           selected_regions=selected_regions,
                           selected_dates=selected_dates,
                           filter_date=filter_date,
                           filter_dates=filter_dates,
                           selected_prices=selected_prices,
                           filter_price=filter_price,
                           filter_prices=filter_prices,
                           filter_refused_shipping=filter_refused_shipping,
                           filter_date_from=filter_date_from,
                           filter_date_to=filter_date_to,
                           regions=regions,
                           filtered_orders_count=filtered_orders_count,
                           filtered_cod=filtered_cod,
                           filtered_net=filtered_net,
                           region_stats=region_stats,
                           company_stats=company_stats,
                           couriers=couriers,
                           companies=companies,
                           statuses=statuses,
                           all_statuses=all_statuses,
                           filter_companies=filter_companies,
                           filter_couriers=filter_couriers,
                           filter_regions=filter_regions,
                           filter_statuses=filter_statuses,
                           company_none_count=company_none_count,
                           courier_none_count=courier_none_count,
                           region_none_count=region_none_count,
                           status_none_count=status_none_count,
                           status_all_returns_count=status_all_returns_count,
                           status_all_inclusive_count=status_all_inclusive_count,
                           status_delivered_uncollected_count=status_delivered_uncollected_count,
                           status_company_collected_count=status_company_collected_count,
                           partial_goods=partial_goods,
                           active_tab=active_tab,
                           scanned_orders=scanned_orders,
                           scanned_query=scanned_tracking,
                           deposit_history=deposit_history,
                           deposit_dates=deposit_dates,
                           deposit_company_map=deposit_company_map,
                           deposit_courier_map=deposit_courier_map,
                           duplicate_phones=duplicate_phones)

def _extract_order_ids_from_request():
    ids = []
    csv_raw = request.form.get('order_ids_csv') or request.args.get('order_ids_csv') or ''
    if csv_raw:
        for part in csv_raw.split(','):
            part = part.strip()
            if part.isdigit():
                ids.append(int(part))
    if not ids:
        raw_list = request.form.getlist('order_ids') or request.args.getlist('order_ids')
        ids = [int(x) for x in raw_list if str(x).isdigit()]
    return ids


@app.route('/export_excel', methods=['GET', 'POST'])
@login_required
def export_excel():
    order_ids = _extract_order_ids_from_request()

    query = Order.query.options(joinedload(Order.company), joinedload(Order.courier))
    
    if order_ids:
        query = query.filter(Order.id.in_(order_ids))
    elif request.method == 'POST' and request.form.get('action') == 'export_excel' and not order_ids:
        flash('لم يتم تحديد أي أوردر لتصديره للإكسيل!', 'warning')
        return redirect(url_for('index', tab='orders'))
    else:
        query, _ = _apply_order_filters(query, request.values)
            
    orders = query.order_by(Order.id.desc()).all()
    
    columns = [
        'رقم البوليصة', 'العميل', 'رقم التليفون', 'العنوان',
        'المنتج', 'الشركة',
        'الإجمالي بالشحن', 'الشحن', 'الإجمالي بدون الشحن (الصافي)',
        'الحالة', 'التاريخ'
    ]
    
    data = []
    for o in orders:
        status_val = o.status or ''
        status_display = status_val
        if o.status == 'مع المندوب' and o.courier:
            status_display = f"مع المندوب ({o.courier.name})"

        cod_val = float(o.cod or 0.0)
        shipping_val = float(o.shipping_fee or 0.0)

        # Accurate calculation strictly matching system rules (cod_expr and net_expr):
        if status_val in ['تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']:
            collected_val = float(o.collected_amount) if o.collected_amount is not None else 0.0
            total_with_shipping = cod_val - collected_val
            shipping = shipping_val
            total_without_shipping = total_with_shipping
            if o.collected_amount is not None and o.collected_amount < cod_val:
                delivered_goods = max(0.0, collected_val - shipping_val)
                returned_goods = max(0.0, cod_val - collected_val)
                status_display = f"{status_val} (المُسلّم: {delivered_goods:g} | المرتجع: {returned_goods:g})"
        else:
            total_with_shipping = cod_val
            shipping = shipping_val
            total_without_shipping = cod_val - shipping_val

        if status_val in ['مرتجع', 'مرتجع شركة']:
            if o.collected_amount is not None and o.collected_amount > 0 and (o.cod is None or o.collected_amount < o.cod):
                status_display = f"{status_val} (بتحصيل شحن: {int(o.collected_amount)} ج.م)"
            elif o.collected_amount is not None and o.collected_amount == 0 and cod_val > 0 and shipping_val > 0:
                status_display = f"{status_val} (بتحصيل شحن: 0)"

        data.append({
            'رقم البوليصة': o.tracking_number or '',
            'العميل': o.client_name or '',
            'رقم التليفون': o.phone or '',
            'العنوان': o.address or '',
            'المنتج': o.content or '',
            'الشركة': o.company.name if o.company else '',
            'الإجمالي بالشحن': total_with_shipping,
            'الشحن': shipping,
            'الإجمالي بدون الشحن (الصافي)': total_without_shipping,
            'الحالة': status_display,
            'التاريخ': o.created_at.strftime('%Y-%m-%d') if o.created_at else ''
        })
        
    df = pd.DataFrame(data, columns=columns)
    
    if not df.empty:
        totals = {
            'رقم البوليصة': 'الإجمالي الكلي',
            'العميل': '',
            'رقم التليفون': '',
            'العنوان': '',
            'المنتج': f'عدد الأوردرات: {len(df)}',
            'الشركة': '',
            'الإجمالي بالشحن': df['الإجمالي بالشحن'].sum(),
            'الشحن': df['الشحن'].sum(),
            'الإجمالي بدون الشحن (الصافي)': df['الإجمالي بدون الشحن (الصافي)'].sum(),
            'الحالة': '',
            'التاريخ': ''
        }
        df = pd.concat([df, pd.DataFrame([totals])], ignore_index=True)
    
    output = BytesIO()
    # use ExcelWriter with rightToLeft for Arabic
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Orders')
        try:
            ws = writer.sheets['Orders']
            ws.views.sheetView[0].rightToLeft = True
        except Exception:
            pass
        
    output.seek(0)
    
    # Build descriptive Arabic filename based on active filters (or exported orders)
    name_parts = []
    if not order_ids:
        sel_statuses = _parse_multi_param(request.values, 'status')
        sel_companies = _parse_multi_param(request.values, 'company_id', 'company')
        sel_couriers = _parse_multi_param(request.values, 'courier_id', 'courier')
        sel_regions = _parse_multi_param(request.values, 'region')
        sel_dates = _parse_multi_param(request.values, 'order_date')
        sel_prices = _parse_multi_param(request.values, 'cod_price')
        req_refused = (request.values.get('refused_shipping') or '').strip()
        req_dup = (request.values.get('duplicates') or '').strip()
        req_search = (request.values.get('search') or '').strip()

        status_label_map = {
            'all_returns': 'كل المرتجعات',
            'all_inclusive': 'كل الحالات',
            'none': 'بدون حالة',
            'refused_shipping': 'رفض الشحن',
            'delivered_uncollected': 'تحصيل غير مقفول',
            'company_collected': 'تم التحصيل للشركة'
        }
        if sel_statuses:
            st_labels = [status_label_map.get(s, s).replace('/', '-') for s in sel_statuses]
            name_parts.append(' و '.join(st_labels))
        if req_refused == '1' and 'رفض الشحن' not in name_parts:
            name_parts.append('رفض الشحن')
        if req_dup == '1':
            name_parts.append('مكرر')

        if sel_companies:
            comp_labels = []
            comp_ids = [int(c) for c in sel_companies if str(c).isdigit()]
            comp_map = {c.id: c.name for c in Company.query.filter(Company.id.in_(comp_ids)).all()} if comp_ids else {}
            for c in sel_companies:
                if c == 'none':
                    comp_labels.append('بدون شركة')
                elif c == 'all':
                    comp_labels.append('كل الشركات')
                elif str(c).isdigit():
                    if int(c) in comp_map:
                        comp_labels.append(comp_map[int(c)])
                else:
                    comp_labels.append(c)
            if comp_labels:
                name_parts.append(' و '.join(comp_labels))

        if sel_couriers:
            cour_labels = []
            cour_ids = [int(c) for c in sel_couriers if str(c).isdigit()]
            cour_map = {c.id: c.name for c in Courier.query.filter(Courier.id.in_(cour_ids)).all()} if cour_ids else {}
            for c in sel_couriers:
                if c == 'none':
                    cour_labels.append('بدون مندوب')
                elif c == 'all':
                    cour_labels.append('كل المناديب')
                elif str(c).isdigit():
                    if int(c) in cour_map:
                        cour_labels.append(cour_map[int(c)])
                else:
                    cour_labels.append(c)
            if cour_labels:
                name_parts.append(' و '.join(cour_labels))

        if sel_regions:
            reg_labels = ['بدون منطقة' if r == 'none' else ('كل المناطق' if r == 'all' else r) for r in sel_regions]
            if reg_labels:
                name_parts.append(' و '.join(reg_labels))

        if sel_dates:
            name_parts.append(' و '.join(sel_dates[:3]))

        if sel_prices:
            name_parts.append('سعر ' + ' و '.join(sel_prices[:3]))

        if not name_parts and req_search:
            name_parts.append(f'بحث {req_search}')
    else:
        # Selected order_ids: infer shared status / company if consistent
        uniq_statuses = list({o.status for o in orders if o.status})
        uniq_companies = list({o.company.name for o in orders if o.company and o.company.name})
        if len(uniq_statuses) == 1:
            name_parts.append(uniq_statuses[0].replace('/', '-'))
        if len(uniq_companies) == 1:
            name_parts.append(uniq_companies[0])
        if not name_parts:
            name_parts.append('أوردرات محددة')

    date_tag = datetime.now().strftime("%Y-%m-%d")
    base_name = ' '.join(name_parts).strip() if name_parts else 'الأوردرات'
    base_name = re.sub(r'[\\/:*?"<>|\r\n]+', ' ', base_name)
    base_name = re.sub(r'\s+', ' ', base_name).strip()[:100]
    filename = f"{base_name} {date_tag}.xlsx"
    
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@app.route('/order/new', methods=['POST'])
def new_order():
    client_name = request.form.get('client_name', '').strip()
    phone = clean_phone_smart(request.form.get('phone', ''))
    address = request.form.get('address', '')
    region = request.form.get('region', '')
    content = request.form.get('content', '')
    company_name = request.form.get('company_name', '').strip()
    
    company_id = None
    if company_name:
        company = Company.query.filter_by(name=company_name).first()
        if not company:
            company = Company(name=company_name, is_active=True)
            db.session.add(company)
            db.session.flush()
        elif company.is_active is False:
            company.is_active = True
        company_id = company.id

    courier_name = request.form.get('courier_name', '').strip()
    courier_id = None
    status = 'مخزن'
    if courier_name:
        courier = Courier.query.filter_by(name=courier_name).first()
        if not courier:
            courier = Courier(name=courier_name, is_active=True)
            db.session.add(courier)
            db.session.flush()
        elif courier.is_active is False:
            courier.is_active = True
        courier_id = courier.id
        status = 'مع المندوب'
        
    try:
        cod = float(request.form.get('cod', 0.0))
        shipping_fee = float(request.form.get('shipping_fee', 0.0))
    except ValueError:
        cod, shipping_fee = 0.0, 0.0
        
    tracking_number = f"SHP-{uuid.uuid4().hex[:6].upper()}"
    
    order = Order(
        tracking_number=tracking_number,
        client_name=client_name,
        phone=phone,
        address=address,
        region=region,
        content=content,
        cod=cod,
        shipping_fee=shipping_fee,
        status=status,
        company_id=company_id,
        courier_id=courier_id,
        collected_amount=cod,
        courier_fee=0.0
    )
    db.session.add(order)
    db.session.commit()
    flash('تمت إضافة الأوردر اليدوي بنجاح!', 'success')
    return redirect(url_for('index', tab='orders'))

SUPPORTED_SPREADSHEET_EXTS = (
    '.xlsx', '.xlsm', '.xltx', '.xltm', '.xls', '.xlsb',
    '.ods', '.csv', '.tsv', '.txt', '.xml', '.html', '.htm'
)


def _parse_html_table_bytes(raw_bytes):
    from html.parser import HTMLParser

    class _TableParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows = []
            self._cur_row = None
            self._cur_cell = None

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            if t == 'tr':
                self._cur_row = []
            elif t in ('td', 'th') and self._cur_row is not None:
                self._cur_cell = []
            elif t == 'br' and self._cur_cell is not None:
                self._cur_cell.append('\n')

        def handle_data(self, data):
            if self._cur_cell is not None:
                self._cur_cell.append(data)

        def handle_endtag(self, tag):
            t = tag.lower()
            if t in ('td', 'th') and self._cur_cell is not None and self._cur_row is not None:
                self._cur_row.append(''.join(self._cur_cell).strip())
                self._cur_cell = None
            elif t == 'tr' and self._cur_row is not None:
                if any(c != '' for c in self._cur_row):
                    self.rows.append(self._cur_row)
                self._cur_row = None

    text = None
    for enc in ('utf-8-sig', 'utf-8', 'cp1256', 'utf-16', 'latin-1'):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    parser = _TableParser()
    parser.feed(text or '')
    return pd.DataFrame(parser.rows)


def _parse_spreadsheetml_xml_bytes(raw_bytes):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(raw_bytes)
    rows = []
    for elem in root.iter():
        if elem.tag.split('}')[-1] == 'Row':
            row_vals = []
            for cell in elem:
                if cell.tag.split('}')[-1] != 'Cell':
                    continue
                idx_attr = None
                for k, v in cell.attrib.items():
                    if k.split('}')[-1] == 'Index' and str(v).isdigit():
                        idx_attr = int(v)
                        break
                if idx_attr is not None:
                    while len(row_vals) < idx_attr - 1:
                        row_vals.append('')
                cell_text = ''
                for child in cell:
                    if child.tag.split('}')[-1] == 'Data':
                        cell_text = (child.text or '').strip()
                        break
                row_vals.append(cell_text)
            if any(str(v).strip() != '' for v in row_vals):
                rows.append(row_vals)
    return pd.DataFrame(rows)


def _parse_delimited_text_bytes(raw_bytes):
    import csv
    import io

    text = None
    for enc in ('utf-8-sig', 'utf-8', 'cp1256', 'utf-16', 'latin-1'):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text or ''
    sample = text[:4096]
    delimiter = ','
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
        delimiter = dialect.delimiter
    except Exception:
        first_line = sample.splitlines()[0] if sample.splitlines() else ''
        counts = {d: first_line.count(d) for d in (',', ';', '\t', '|')}
        best_d = max(counts, key=counts.get)
        if counts[best_d] > 0:
            delimiter = best_d

    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    return pd.DataFrame(rows)


def _read_uploaded_spreadsheet(raw_bytes, filename):
    """
    Universal spreadsheet reader supporting:
    .xlsx, .xlsm, .xltx, .xltm (openpyxl, skips Excel AutoFilter hidden rows),
    .xls (xlrd + HTML-table/SpreadsheetML fallback for store exports),
    .xlsb (pyxlsb), .ods (odfpy), .csv/.tsv/.txt (UTF-8 & Windows-1256 Arabic),
    .xml (SpreadsheetML), .html/.htm tables.
    Returns (DataFrame, hidden_skipped_count).
    """
    fname = (filename or '').lower().strip()
    head_bytes = raw_bytes[:512]
    head_lower = head_bytes.lstrip().lower()
    is_zip = raw_bytes[:4] == b'PK\x03\x04'
    is_ole2 = raw_bytes[:4] == b'\xd0\xcf\x11\xe0'
    hidden_skipped = 0

    # 1. OpenXML Excel (.xlsx, .xlsm, .xltx, .xltm) — respects Excel AutoFilter hidden rows!
    if fname.endswith(('.xlsx', '.xlsm', '.xltx', '.xltm')) or (is_zip and not fname.endswith(('.ods', '.xlsb'))):
        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(raw_bytes), data_only=True)
        ws = wb.active
        visible_rows = []
        for r_idx, row_vals in enumerate(ws.iter_rows(values_only=True), start=1):
            dim = ws.row_dimensions.get(r_idx)
            if dim is not None and dim.hidden:
                hidden_skipped += 1
                continue
            visible_rows.append(list(row_vals))
        return pd.DataFrame(visible_rows), hidden_skipped

    # 2. Excel Binary (.xlsb)
    if fname.endswith('.xlsb'):
        return pd.read_excel(BytesIO(raw_bytes), header=None, engine='pyxlsb'), 0

    # 3. OpenDocument Spreadsheet (.ods)
    if fname.endswith('.ods'):
        return pd.read_excel(BytesIO(raw_bytes), header=None, engine='odf'), 0

    # 4. Legacy Excel (.xls): could be real binary OLE2, XML SpreadsheetML, HTML table disguised as .xls, or CSV
    if fname.endswith('.xls'):
        if is_ole2:
            return pd.read_excel(BytesIO(raw_bytes), header=None, engine='xlrd'), 0
        if head_lower.startswith(b'<?xml') or b'<workbook' in head_lower:
            return _parse_spreadsheetml_xml_bytes(raw_bytes), 0
        if b'<table' in head_lower or b'<html' in head_lower or b'<tr' in head_lower:
            return _parse_html_table_bytes(raw_bytes), 0
        try:
            return pd.read_excel(BytesIO(raw_bytes), header=None, engine='xlrd'), 0
        except Exception:
            return _parse_delimited_text_bytes(raw_bytes), 0

    # 5. XML SpreadsheetML (.xml) — check BEFORE HTML so <Table> inside XML isn't mistaken for HTML <table>
    if fname.endswith('.xml') or head_lower.startswith(b'<?xml') or b'<workbook' in head_lower:
        return _parse_spreadsheetml_xml_bytes(raw_bytes), 0

    # 6. HTML tables (.html, .htm)
    if fname.endswith(('.html', '.htm')) or b'<table' in head_lower or b'<html' in head_lower:
        return _parse_html_table_bytes(raw_bytes), 0

    # 7. Delimited text (.csv, .tsv, .txt)
    return _parse_delimited_text_bytes(raw_bytes), 0


@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        flash('لم يتم العثور على ملف', 'danger')
        return redirect(url_for('index'))
    file = request.files['file']
    if file.filename == '':
        flash('لم يتم اختيار ملف', 'danger')
        return redirect(url_for('index'))
    if file and file.filename.lower().endswith(SUPPORTED_SPREADSHEET_EXTS):
        company_name_input = request.form.get('company_name', '').strip()
        if not company_name_input:
            flash('يجب كتابة اسم الشركة!', 'danger')
            return redirect(url_for('index'))
            
        try:
            raw_bytes = file.read()
            df, hidden_skipped = _read_uploaded_spreadsheet(raw_bytes, file.filename)
            success_count = 0
            
            def normalize_arabic(text):
                if not isinstance(text, str): return ""
                text = str(text).replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا')
                text = text.replace('ة', 'ه')
                return text.lower().strip()

            col_map = {'name': -1, 'phone': -1, 'address': -1, 'region': -1, 'city': -1, 'cod': -1, 'shipping': -1, 'company': -1, 'content': -1}
            header_row_idx = 0
            
            # Scan first 20 rows to find the headers
            for idx, row in df.head(20).iterrows():
                found_keys = 0
                temp_map = {'name': -1, 'phone': -1, 'address': -1, 'region': -1, 'city': -1, 'cod': -1, 'shipping': -1, 'company': -1, 'content': -1}
                cod_priority = 999
                
                for c_idx, val in enumerate(row):
                    norm_val = normalize_arabic(val)
                    if not norm_val or norm_val == 'nan': continue
                    
                    # Split into words to avoid substring matches in data (like 'قاسم' matching 'اسم')
                    words = re.findall(r'[\w\u0600-\u06FF]+', norm_val)
                    
                    if temp_map['name'] == -1 and (
                        any(k in norm_val for k in ['fullname', 'full name', 'client name', 'customer name', 'receiver name'])
                        or any(k in words for k in ['عميل', 'العميل', 'مستلم', 'المستلم', 'اسم', 'الاسم', 'name', 'customer', 'client', 'receiver'])
                    ) and not any(bad in norm_val for bad in ['صفح', 'شرك', 'company', 'page', 'product', 'item', 'store']):
                        temp_map['name'] = c_idx; found_keys += 1
                    elif temp_map['phone'] == -1 and any(k in norm_val for k in ['تليفون', 'موبايل', 'هاتف', 'phone', 'mobile', 'tel', 'رقم']):
                        if 'فاتور' not in norm_val and 'بوليص' not in norm_val and 'سيريال' not in norm_val and 'حساب' not in norm_val and 'قوم' not in norm_val and 'order' not in norm_val:
                            temp_map['phone'] = c_idx; found_keys += 1
                    elif temp_map['address'] == -1 and any(k in norm_val for k in ['عنوان', 'address', 'street']):
                        temp_map['address'] = c_idx; found_keys += 1
                    elif temp_map['region'] == -1 and any(k in norm_val for k in ['محافظ', 'منطق', 'governorate', 'region', 'area', 'zone']):
                        temp_map['region'] = c_idx; found_keys += 1
                    elif temp_map['city'] == -1 and any(k in norm_val for k in ['مدين', 'مركز', 'city', 'town']):
                        temp_map['city'] = c_idx; found_keys += 1
                    elif temp_map['shipping'] == -1 and any(k in norm_val for k in ['شحن', 'توصيل', 'shipping', 'delivery fee', 'delivery cost']):
                        temp_map['shipping'] = c_idx; found_keys += 1
                    elif temp_map['company'] == -1 and any(k in norm_val for k in ['شرك', 'صفح', 'بيدج', 'page', 'company', 'merchant', 'vendor', 'brand']):
                        temp_map['company'] = c_idx; found_keys += 1
                    elif temp_map['content'] == -1 and any(k in norm_val for k in ['محتوى', 'منتج', 'الاوردر', 'تفاصيل', 'بيان', 'مطلوب', 'variant', 'product', 'item', 'content', 'description', 'sku']):
                        temp_map['content'] = c_idx; found_keys += 1
                    else:
                        # COD priority: 0 is highest
                        cod_keywords = ['متبقى', 'المتبقى', 'متبقي', 'المتبقي', 'صافى', 'الصافى', 'صافي', 'الصافي', 'تحصيل', 'اجمالى', 'الاجمالى', 'اجمالي', 'الاجمالي', 'مطلوب', 'المطلوب', 'total cost', 'grand total', 'cod', 'total', 'amount', 'price', 'cost']
                        for p, k in enumerate(cod_keywords):
                            if k in norm_val:
                                if p < cod_priority:
                                    if cod_priority == 999: found_keys += 1
                                    temp_map['cod'] = c_idx
                                    cod_priority = p
                                break
                
                # Require at least 3 columns to match to confidently call it a header row
                if found_keys >= 3:
                    col_map = temp_map
                    header_row_idx = idx
                    break

            # Find or create the company provided by the user
            company = Company.query.filter_by(name=company_name_input).first()
            if not company:
                company = Company(name=company_name_input, is_active=True)
                db.session.add(company)
                db.session.commit()
            elif company.is_active is False:
                company.is_active = True
                db.session.commit()

            batch_id = str(uuid.uuid4().hex[:8])
            
            def get_cell(row, c_idx, default=''):
                if c_idx != -1 and c_idx < len(row):
                    val = row.iloc[c_idx]
                    return val if pd.notna(val) else default
                return default

            for index, row in df.iterrows():
                # Skip the header row and anything above it
                if index <= header_row_idx:
                    continue
                    
                try:
                    client_name = str(get_cell(row, col_map['name'])).strip()
                    raw_phone = get_cell(row, col_map['phone'])
                    phone = clean_phone_smart(raw_phone)
                    
                    if client_name.lower() == 'nan': client_name = ''
                    if not client_name and not phone:
                        continue
                    if not phone and normalize_arabic(client_name) in ('الاجمالي', 'اجمالي', 'المجموع', 'total', 'grand total'):
                        continue
                    
                    tracking_number = f"SHP-{uuid.uuid4().hex[:6].upper()}"
                        
                    address_part1 = str(get_cell(row, col_map['region'])).strip()
                    address_part2 = str(get_cell(row, col_map['city'])).strip()
                    address_part3 = str(get_cell(row, col_map['address'])).strip()
                    
                    full_address = " - ".join([p for p in [address_part1, address_part2, address_part3] if p and p.lower() != 'nan'])
                    region = 'غير محدد'
                    
                    cod_val = get_cell(row, col_map['cod'], 0.0)
                    shipping_val = get_cell(row, col_map['shipping'], 70.0)
                    content_val = str(get_cell(row, col_map['content'])).strip()
                    if content_val.lower() == 'nan':
                        content_val = ''
                    else:
                        content_val = re.sub(r'\s*[\r\n]+\s*', ' | ', content_val)
                    def parse_float(val, default_val=0.0):
                        if pd.isna(val) or str(val).strip() == '': return default_val
                        if isinstance(val, (int, float)): return float(val)
                        cleaned = re.sub(r'[^\d.]', '', str(val))
                        try:
                            return float(cleaned) if cleaned else default_val
                        except ValueError:
                            return default_val

                    cod = parse_float(cod_val, 0.0)
                    shipping_fee = parse_float(shipping_val, 70.0)
                    
                    order_company_id = company.id
                    order = Order(
                        tracking_number=tracking_number,
                        client_name=client_name,
                        phone=phone,
                        address=full_address,
                        region=region,
                        cod=cod,
                        shipping_fee=shipping_fee,
                        status='مخزن',
                        company_id=order_company_id,
                        batch_id=batch_id,
                        content=content_val,
                        created_at=datetime.now(),
                        collected_amount=cod,
                        courier_fee=0.0
                    )
                    db.session.add(order)
                    success_count += 1
                except Exception as e:
                    app.logger.error(f"Error processing row {index}: {e}")
                    continue
                    
            db.session.commit()
            hidden_note = f' (تم تجاهل {hidden_skipped} صف مخفي بفلتر الإكسيل)' if hidden_skipped > 0 else ''
            flash(f'تم رفع وحفظ {success_count} أوردر بنجاح!{hidden_note} راجع الأوردرات في هذا الجدول ثم يمكنك تحديدها جميعاً والضغط على (طباعة البوالص).', 'success')
            return redirect(url_for('index', search=batch_id, tab='orders'))
            
        except Exception as e:
            flash(f'حدث خطأ أثناء قراءة الملف: {str(e)}', 'danger')
            return redirect(url_for('index'))
    else:
        flash('صيغة الملف غير مدعومة! الصيغ المدعومة: xlsx, xls, xlsm, xlsb, ods, csv, tsv, xml', 'danger')
        return redirect(url_for('index'))

@app.route('/print/<batch_id>')
def print_batch(batch_id):
    orders_to_print = Order.query.options(joinedload(Order.company), joinedload(Order.courier)).filter_by(batch_id=batch_id).all()
    if not orders_to_print:
        flash('لا توجد أوردرات في هذه الدفعة لطباعتها', 'warning')
        return redirect(url_for('index', tab='orders'))
    return render_template('print.html', orders=orders_to_print)

@app.route('/api/order/<int:order_id>', methods=['GET'])
def api_order(order_id):
    order = Order.query.get_or_404(order_id)
    return {
        'id': order.id,
        'tracking_number': order.tracking_number,
        'client_name': order.client_name,
        'phone': order.phone,
        'region': order.region,
        'address': order.address,
        'cod': order.cod,
        'shipping_fee': order.shipping_fee,
        'content': order.content or '',
        'company_name': order.company.name if order.company else '',
        'courier_name': order.courier.name if order.courier else '',
        'status': order.status,
        'collected_amount': order.collected_amount if order.collected_amount is not None else order.cod,
        'courier_fee': order.courier_fee if order.courier_fee is not None else 0
    }

@app.route('/api/scan', methods=['GET'])
def api_scan():
    query = request.args.get('q', '').strip()
    if not query:
        return {'error': 'No query provided'}, 400
        
    eng_query = query.translate(_ARABIC_TO_ENGLISH_DIGITS)
    orders_q = Order.query.options(joinedload(Order.company), joinedload(Order.courier))

    # Scope scan strictly to active filters whenever requested by the Orders tab scanner (or filter params present)
    has_filter_params = (
        request.args.get('use_filters') == '1' or
        any(request.args.getlist(k) for k in ('status', 'company_id', 'company', 'courier_id', 'courier', 'region', 'order_date', 'cod_price', 'duplicates', 'refused_shipping', 'date_from', 'date_to'))
    )
    if has_filter_params:
        orders_q, _ = _apply_order_filters(orders_q, request.args)

    orders = orders_q.filter(or_(
        Order.tracking_number.ilike(f'%{query}%'),
        Order.tracking_number.ilike(f'%{eng_query}%'),
        Order.phone.ilike(f'%{query}%'),
        Order.phone.ilike(f'%{eng_query}%'),
        Order.client_name.ilike(f'%{query}%'),
        Order.client_name.ilike(f'%{eng_query}%'),
        Order.content.ilike(f'%{query}%')
    )).order_by(Order.id.desc()).all()
    
    if not orders:
        err_msg = 'لا يوجد أوردر مطابق داخل الفلتر الحالي' if has_filter_params else 'لا يوجد أوردر مطابق'
        return {'error': err_msg}, 404
        
    result = []
    for o in orders:
        result.append({
            'id': o.id,
            'tracking_number': o.tracking_number,
            'created_at': o.created_at.strftime('%Y-%m-%d') if o.created_at else '',
            'company_name': o.company.name if o.company else '',
            'client_name': o.client_name or '',
            'phone': o.phone or '',
            'address': o.address or '',
            'region': o.region or '',
            'content': o.content or '',
            'cod': o.cod or 0.0,
            'shipping_fee': o.shipping_fee or 0.0,
            'collected_amount': o.collected_amount,
            'status': o.status or 'مخزن',
            'courier_name': o.courier.name if o.courier else '',
            'is_copied': bool(o.is_copied)
        })
    return {'orders': result}

@app.route('/api/order/<int:order_id>/copy', methods=['POST'])
def api_order_copy(order_id):
    order = Order.query.get_or_404(order_id)
    order.is_copied = True
    db.session.commit()
    return {'success': True}

def reverse_order_treasury_collection(order, reason="", amount=None):
    """
    If an order was settled (delivered, partial delivery, etc.) and net cash entered the treasury,
    reverse that collection from treasury and reset settlement fields.
    """
    if amount is not None:
        net_amount = amount
    else:
        net_amount = (order.collected_amount or 0.0) - (order.courier_fee or 0.0)

    if (order.courier_settled or amount is not None) and net_amount > 0:
        tx_type = 'استرجاع_مخزن' if 'مخزن' in reason else 'إلغاء_تسليم'
        reversal_tx = TreasuryTransaction(
            amount=-net_amount,
            method='كاش',
            tx_type=tx_type,
            entity_id=order.courier_id,
            notes=f'خصم من الخزينة للأوردر {order.tracking_number} ({reason})'
        )
        db.session.add(reversal_tx)
    order.courier_settled = False
    order.company_settled = False
    order.collected_amount = None
    order.courier_fee = None

@app.route('/scan', methods=['POST'])
def scan():
    tracking_number = request.form.get('tracking_number', '').strip()
    action = request.form.get('action')
    courier_id = request.form.get('courier_id')
    
    if tracking_number and action:
        order = Order.query.filter_by(tracking_number=tracking_number).first()
        if order:
            if action == 'assign_courier' and courier_id:
                if order.courier_settled:
                    reverse_order_treasury_collection(order, reason='إعادة تسليم للمندوب عبر الباركود')
                order.status = 'مع المندوب'
                order.courier_id = int(courier_id)
                db.session.commit()
                flash(f'تم تسليم الأوردر {tracking_number} للمندوب بنجاح!', 'success')
            elif action == 'set_region':
                region_name = request.form.get('region_name')
                if not region_name:
                    flash('يجب كتابة اسم المنطقة.', 'danger')
                    return redirect(url_for('index', tab='orders'))
                order.region = region_name
                db.session.commit()
                flash('تم تحديد المنطقة بنجاح.', 'success')
            elif action == 'return_company':
                if order.status in ['تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']:
                    order.status = 'مرتجع شركة جزئي'
                    order.courier_settled = True
                    order.courier_id = None
                    db.session.commit()
                    flash(f'تم تحويل الأوردر {tracking_number} لمرتجع شركة جزئي مع حفظ تفاصيل التسليم الجزئي', 'dark')
                else:
                    if order.status == 'تم التوصيل' and order.courier_settled:
                        reverse_order_treasury_collection(order, reason='تحويل لمرتجع شركة عبر الباركود')
                    order.status = 'مرتجع شركة'
                    order.courier_settled = True
                    order.courier_id = None
                    db.session.commit()
                    flash(f'تم تحويل الأوردر {tracking_number} لمرتجع شركة', 'dark')
            elif action == 'return':
                if not order.courier_settled:
                    order.collected_amount = None
                    order.courier_fee = None
                order.status = 'مرتجع'
                order.courier_id = None
                db.session.commit()
                flash(f'تم تحويل الأوردر {tracking_number} لمرتجع', 'danger')
            return redirect(url_for('index', tab='scan'))
    
    # If it's just a scan without action (initial scan) or failed action
    return redirect(url_for('index', tab='scan', scanned=tracking_number))

def _bulk_delete_orders_fast(target_order_ids, orders_meta=None):
    """
    Crash-proof, fast chunked deletion of orders:
    1. Preserves treasury cash/wallet balances (deleting old delivered/returned orders never reverses historical cash).
    2. Banks unarchived shipping profit of deleted settled orders into a single 'ربح_أوردر_محذوف' row (method='أرباح')
       so the Collected Profit card stays 100% intact until the user manually resets the monthly cycle!
    3. Deletes dependent CourierSettlementOrder rows and unlinks CompanySettlementOrder snapshots.
    4. Bulk deletes Order rows in chunks of 1000 (finishes 5,000+ rows in < 0.5s).
    """
    if not target_order_ids:
        return 0

    chunk_size = 1000
    banked_profit = 0.0
    banked_count = 0
    for i in range(0, len(target_order_ids), chunk_size):
        chunk = target_order_ids[i:i + chunk_size]
        profit_rows = db.session.query(
            Order.status,
            Order.shipping_fee,
            Order.courier_fee,
            Order.collected_amount
        ).filter(
            Order.id.in_(chunk),
            Order.courier_settled == True,
            or_(Order.profit_archived == False, Order.profit_archived.is_(None)),
            or_(
                Order.status.in_(['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']),
                and_(Order.status.in_(['مرتجع', 'مرتجع شركة']), Order.collected_amount > 0)
            )
        ).all()
        for st, ship_v, fee_v, coll_v in profit_rows:
            banked_profit += _calc_order_shipping_profit(st, ship_v, fee_v, coll_v)
            banked_count += 1

    if banked_count > 0:
        db.session.add(TreasuryTransaction(
            amount=round(banked_profit, 2),
            method='أرباح',
            tx_type='ربح_أوردر_محذوف',
            entity_id=banked_count,
            notes=f'حفظ أرباح {banked_count} أوردر تم مسحهم للتنظيف'
        ))

    deleted_total = 0
    for i in range(0, len(target_order_ids), chunk_size):
        chunk = target_order_ids[i:i + chunk_size]
        CourierSettlementOrder.query.filter(
            CourierSettlementOrder.order_id.in_(chunk)
        ).delete(synchronize_session=False)
        CompanySettlementOrder.query.filter(
            CompanySettlementOrder.order_id.in_(chunk)
        ).update({CompanySettlementOrder.order_id: None}, synchronize_session=False)
        deleted_total += Order.query.filter(
            Order.id.in_(chunk)
        ).delete(synchronize_session=False)

    db.session.commit()
    return deleted_total


@app.route('/order/<int:order_id>/delete', methods=['POST'])
def delete_order(order_id):
    order = Order.query.get_or_404(order_id)
    _bulk_delete_orders_fast(
        [order.id],
        [(order.id, order.tracking_number, order.courier_id, order.courier_settled, order.collected_amount, order.courier_fee)]
    )
    flash('تم مسح الأوردر بنجاح', 'success')
    return redirect(url_for('index', tab='orders'))

@app.route('/orders/bulk_action', methods=['POST'])
def bulk_action():
    action = request.form.get('action')
    apply_to_all_filtered = request.form.get('apply_to_all_filtered') == '1'
    order_ids = _extract_order_ids_from_request()
    courier_name = request.form.get('courier_name', '').strip()
    region_name = request.form.get('bulk_region_name', '').strip()
    fee_raw = request.form.get('bulk_shipping_fee', '').strip()

    if action == 'delete':
        if apply_to_all_filtered:
            base_q, _ = _apply_order_filters(Order.query, request.form)
            orders_meta = base_q.with_entities(
                Order.id,
                Order.tracking_number,
                Order.courier_id,
                Order.courier_settled,
                Order.collected_amount,
                Order.courier_fee
            ).all()
            target_ids = [row[0] for row in orders_meta]
            if not target_ids:
                flash('لا توجد أوردرات مطابقة للفلتر لمسحها!', 'warning')
                return redirect(url_for('index', tab='orders'))
            deleted_count = _bulk_delete_orders_fast(target_ids, orders_meta=orders_meta)
            flash(f'تم مسح جميع الأوردرات المطابقة للفلتر ({deleted_count} أوردر) نهائياً بنجاح', 'success')
            return redirect(url_for('index', tab='orders'))

        if not order_ids:
            flash('لم يتم تحديد أي أوردر!', 'danger')
            return redirect(url_for('index', tab='orders'))

        deleted_count = _bulk_delete_orders_fast(order_ids)
        flash(f'تم مسح {deleted_count} أوردر بنجاح', 'success')
        return redirect(url_for('index', tab='orders'))

    if apply_to_all_filtered:
        base_q, _ = _apply_order_filters(Order.query.options(joinedload(Order.company), joinedload(Order.courier)), request.form)
        orders_to_update = base_q.all()
        order_ids = [o.id for o in orders_to_update]
        if not order_ids:
            flash('لا توجد أوردرات مطابقة للفلتر!', 'warning')
            return redirect(url_for('index', tab='orders'))
    else:
        if not order_ids:
            flash('لم يتم تحديد أي أوردر!', 'danger')
            return redirect(url_for('index', tab='orders'))
        orders_to_update = Order.query.options(joinedload(Order.company), joinedload(Order.courier)).filter(Order.id.in_(order_ids)).all()

    if action == 'print_selected':
        return render_template('print.html', orders=orders_to_update)

    if action == 'export_excel':
        return export_excel()

    if action == 'unmark_company_collected':
        cnt = 0
        for order in orders_to_update:
            if order.company_collected:
                order.company_collected = False
                order.company_settlement_id = None
                cnt += 1
        db.session.commit()
        flash(f'تم إلغاء علامة "تم التحصيل للشركة" من {cnt} أوردر بنجاح.', 'info')
        return redirect(url_for('index', tab='orders'))

    updated_details = []

    # 1. Assign courier if courier_name is provided
    if courier_name:
        courier = Courier.query.filter_by(name=courier_name).first()
        if not courier:
            courier = Courier(name=courier_name, is_active=True)
            db.session.add(courier)
            db.session.flush() # get ID
        elif courier.is_active is False:
            courier.is_active = True
            
        for order in orders_to_update:
            if order.courier_settled:
                reverse_order_treasury_collection(order, reason=f'إعادة تسليم للمندوب {courier_name}')
            order.courier_id = courier.id
            if action not in ['warehouse', 'delivered', 'return', 'return_company']:
                order.status = 'مع المندوب'
        updated_details.append(f'المندوب: {courier_name}')

    # 2. Set region if provided
    if region_name:
        for order in orders_to_update:
            order.region = region_name
        updated_details.append(f'المنطقة: {region_name}')

    # 3. Set shipping fee if provided
    if fee_raw:
        try:
            new_fee = float(fee_raw)
            for order in orders_to_update:
                order.shipping_fee = new_fee
            updated_details.append(f'سعر الشحن: {new_fee} ج.م')
        except ValueError:
            flash('سعر الشحن يجب أن يكون رقماً صحيحاً.', 'danger')

    # 4. Handle specific status actions
    if action == 'warehouse':
        for order in orders_to_update:
            reverse_order_treasury_collection(order, reason='استرجاع للمخزن')
            order.status = 'مخزن'
            order.courier_id = None
        updated_details.append('الحالة: مخزن')
    elif action == 'return_company':
        has_partial_converted = False
        for order in orders_to_update:
            if order.status in ['تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']:
                # Preserve collected_amount & courier_fee and mark as partial company return
                order.status = 'مرتجع شركة جزئي'
                order.courier_settled = True
                order.courier_id = None
                has_partial_converted = True
            else:
                if order.status == 'تم التوصيل' and order.courier_settled:
                    reverse_order_treasury_collection(order, reason='تحويل لمرتجع شركة')
                else:
                    order.collected_amount = None
                    order.courier_fee = None
                order.status = 'مرتجع شركة'
                order.courier_settled = True
                order.courier_id = None
        updated_details.append('الحالة: مرتجع شركة جزئي' if (has_partial_converted and len(orders_to_update) == 1) else 'الحالة: مرتجع شركة')
    elif action == 'delivered':
        for order in orders_to_update:
            order.status = 'تم التوصيل'
            if order.collected_amount is None:
                order.collected_amount = order.cod
        updated_details.append('الحالة: تم التوصيل')
    elif action == 'return':
        for order in orders_to_update:
            if not order.courier_settled:
                order.collected_amount = None
                order.courier_fee = None
            order.status = 'مرتجع'
            order.courier_id = None
        updated_details.append('الحالة: مرتجع')
    elif action == 'unmark_copied':
        for order in orders_to_update:
            order.is_copied = False
        updated_details.append('إلغاء علامة النسخ')

    db.session.commit()

    if updated_details:
        details_str = ' | '.join(updated_details)
        flash(f'تم تطبيق التعديلات على {len(order_ids)} أوردر بنجاح ({details_str})', 'success')
    else:
        flash('لم تقم بتحديد أي تعديل لتطبيقه على الأوردرات المحددة.', 'warning')

    return redirect(url_for('index', tab='orders'))

@app.route('/order/<int:order_id>/edit', methods=['POST'])
def edit_order(order_id):
    order = Order.query.get_or_404(order_id)
    old_status = order.status
    old_settled = order.courier_settled
    old_collected = order.collected_amount or 0.0
    old_fee = order.courier_fee or 0.0
    old_net = old_collected - old_fee
    
    order.client_name = request.form.get('client_name', order.client_name)
    raw_phone = request.form.get('phone')
    if raw_phone is not None:
        order.phone = clean_phone_smart(raw_phone)
    order.address = request.form.get('address', order.address)
    order.region = request.form.get('region', order.region)
    new_status = request.form.get('status', order.status)
    order.content = request.form.get('content', order.content)
    
    company_name = request.form.get('company_name', '').strip()
    if company_name:
        c = Company.query.filter_by(name=company_name).first()
        if not c:
            c = Company(name=company_name, is_active=True)
            db.session.add(c)
            db.session.flush()
        elif c.is_active is False:
            c.is_active = True
        order.company_id = c.id
    else:
        order.company_id = None
    
    try:
        order.cod = float(request.form.get('cod') or order.cod)
        order.shipping_fee = float(request.form.get('shipping_fee') or order.shipping_fee)
        
        col_amt = request.form.get('collected_amount')
        if col_amt and col_amt.strip() != "":
            order.collected_amount = float(col_amt)
        else:
            order.collected_amount = None
            
        c_fee = request.form.get('courier_fee')
        if c_fee and c_fee.strip() != "":
            order.courier_fee = float(c_fee)
        else:
            order.courier_fee = None
            
        courier_name = request.form.get('courier_name', '').strip()
        if courier_name:
            c = Courier.query.filter_by(name=courier_name).first()
            if not c:
                c = Courier(name=courier_name, is_active=True)
                db.session.add(c)
                db.session.flush()
            elif c.is_active is False:
                c.is_active = True
            order.courier_id = c.id
            if new_status in ['مخزن', 'جديد بالمخزن']:
                new_status = 'مع المندوب'
        elif 'courier_name' in request.form and not courier_name:
            order.courier_id = None
            
    except ValueError:
        pass

    order.status = new_status
    if new_status in ['مرتجع', 'مرتجع شركة']:
        if order.collected_amount is not None and order.cod and order.collected_amount >= order.cod and order.cod > (order.shipping_fee or 0):
            order.collected_amount = None

    # Status transitions & Treasury accounting logic
    new_collected = order.collected_amount or 0.0
    new_fee = order.courier_fee or 0.0
    new_net = new_collected - new_fee

    if new_status in ['مخزن', 'مع المندوب', 'مؤجل']:
        # Leaving delivered/return settlement to go back to warehouse or courier:
        if old_settled and old_net > 0:
            reverse_order_treasury_collection(order, reason=f'تغيير الحالة إلى {new_status}', amount=old_net)
        else:
            order.courier_settled = False
            order.company_settled = False
            order.collected_amount = None
            order.courier_fee = None
            
        if new_status == 'مخزن' and not courier_name:
            order.courier_id = None
            
    elif new_status in ['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع']:
        if old_settled:
            # Already settled before, adjust if amounts changed
            diff = new_net - old_net
            if diff != 0:
                tx = TreasuryTransaction(
                    amount=diff,
                    method='كاش',
                    tx_type='تعديل_تحصيل',
                    entity_id=order.courier_id,
                    notes=f'تعديل تحصيل للأوردر {order.tracking_number} (فارق {diff:+.2f} ج.م)'
                )
                db.session.add(tx)
        else:
            if new_net > 0:
                # First-time settlement via edit modal
                tx = TreasuryTransaction(
                    amount=new_net,
                    method='كاش',
                    tx_type='تحصيل_من_مندوب',
                    entity_id=order.courier_id,
                    notes=f'تحصيل نقدي للأوردر {order.tracking_number} ({new_status})'
                )
                db.session.add(tx)
                order.courier_settled = True
            elif new_status == 'مرتجع':
                order.courier_settled = True

    elif new_status in ['مرتجع شركة', 'مرتجع شركة جزئي']:
        if old_status == 'تسليم جزئي / مرتجع' and order.collected_amount is not None and order.cod and 0 < order.collected_amount < order.cod:
            order.status = 'مرتجع شركة جزئي'
        elif old_settled and old_net > 0 and old_status == 'تم التوصيل':
            reverse_order_treasury_collection(order, reason='تحويل لمرتجع شركة', amount=old_net)
        order.courier_settled = True
    
    db.session.commit()
    flash('تم تعديل الأوردر بنجاح', 'success')
    return redirect(url_for('index', tab='orders'))

@app.route('/order/<int:order_id>/settlement_edit', methods=['POST'])
@login_required
def order_settlement_edit(order_id):
    order = Order.query.get_or_404(order_id)
    old_status = order.status
    old_settled = order.courier_settled
    old_collected = order.collected_amount or 0.0
    old_fee = order.courier_fee or 0.0
    old_net = old_collected - old_fee
    
    status_choice = request.form.get('status_choice', order.status).strip()
    
    try:
        shipping_fee = float(request.form.get('shipping_fee', order.shipping_fee or 70.0))
        order.shipping_fee = shipping_fee
    except:
        pass
        
    courier_name = request.form.get('courier_name', '').strip()
    if courier_name:
        c = Courier.query.filter_by(name=courier_name).first()
        if not c:
            c = Courier(name=courier_name, is_active=True)
            db.session.add(c)
            db.session.flush()
        elif c.is_active is False:
            c.is_active = True
        order.courier_id = c.id

    if status_choice == 'مخزن':
        # Revert completely to warehouse:
        if old_settled and old_net > 0:
            reverse_order_treasury_collection(order, reason='إعادة للمخزن من تفاصيل الأرباح', amount=old_net)
        else:
            order.courier_settled = False
            order.company_settled = False
            order.collected_amount = None
            order.courier_fee = None
        order.status = 'مخزن'
        flash(f'تمت إعادة الأوردر {order.tracking_number} إلى المخزن وإلغاء تسليمه.', 'success')
    else:
        if status_choice == 'مرتجع_بدون_شحن':
            order.status = 'مرتجع'
            order.collected_amount = 0.0
            try:
                order.courier_fee = float(request.form.get('courier_fee', 0.0) or 0.0)
            except:
                order.courier_fee = 0.0
        elif status_choice == 'مرتجع_بشحن':
            order.status = 'مرتجع'
            try:
                col = float(request.form.get('collected_amount', order.shipping_fee or 0.0) or 0.0)
            except:
                col = order.shipping_fee or 0.0
            order.collected_amount = col if col >= 0 else (order.shipping_fee or 70.0)
            try:
                order.courier_fee = float(request.form.get('courier_fee', 0.0) or 0.0)
            except:
                order.courier_fee = 0.0
        else:
            order.status = status_choice
            try:
                order.collected_amount = float(request.form.get('collected_amount', 0.0) or 0.0)
            except:
                order.collected_amount = order.cod if status_choice == 'تم التوصيل' else 0.0
            try:
                order.courier_fee = float(request.form.get('courier_fee', 0.0) or 0.0)
            except:
                order.courier_fee = 0.0

        order.courier_settled = True
        new_collected = order.collected_amount or 0.0
        new_fee = order.courier_fee or 0.0
        new_net = new_collected - new_fee
        
        # Adjust treasury
        if old_settled:
            diff = new_net - old_net
            if diff != 0:
                tx = TreasuryTransaction(
                    amount=diff,
                    method='كاش',
                    tx_type='تعديل_تحصيل',
                    entity_id=order.courier_id,
                    notes=f'تعديل تسليم للأوردر {order.tracking_number} (فارق {diff:+.2f} ج.م)'
                )
                db.session.add(tx)
        else:
            if new_net > 0:
                tx = TreasuryTransaction(
                    amount=new_net,
                    method='كاش',
                    tx_type='تحصيل_من_مندوب',
                    entity_id=order.courier_id,
                    notes=f'تحصيل نقدي للأوردر {order.tracking_number} ({order.status})'
                )
                db.session.add(tx)
        flash(f'تم تعديل تسليم الأوردر {order.tracking_number} وتحديث الأرباح بنجاح!', 'success')

    db.session.commit()
    return redirect(url_for('index', tab='dashboard'))

@app.route('/api/reset_db', methods=['POST'])
def reset_db():
    try:
        # Delete all records from all tables
        db.session.query(CompanySettlementOrder).delete()
        db.session.query(CompanySettlement).delete()
        db.session.query(ProfitArchive).delete()
        db.session.query(CourierAccountTx).delete()
        db.session.query(CourierSettlementOrder).delete()
        db.session.query(CourierSettlement).delete()
        db.session.query(TreasuryTransaction).delete()
        db.session.query(Order).delete()
        db.session.query(Courier).delete()
        db.session.query(Company).delete()
        db.session.commit()
        flash('تم تصفير قاعدة البيانات ومسح كل البيانات بنجاح! السيستم الآن جديد تماماً.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء تصفير قاعدة البيانات.', 'danger')
    return redirect(url_for('index', tab='dashboard'))


@app.route('/company/new', methods=['POST'])
@login_required
def create_company():
    try:
        company_name = request.form.get('name', '').strip()
        redirect_to = request.form.get('redirect_to', 'company_accounting')
        
        if not company_name:
            flash('يرجى كتابة اسم الشركة!', 'warning')
            return redirect(url_for('company_accounting'))
            
        existing = Company.query.filter(db.func.lower(Company.name) == company_name.lower()).first()
        if existing:
            if existing.is_active is False:
                existing.is_active = True
                db.session.commit()
                flash(f'تم استرجاع الشركة "{existing.name}" من الشركات المخفية إلى القائمة بنجاح!', 'success')
            else:
                flash(f'الشركة "{existing.name}" مسجلة بالفعل في السيستم!', 'info')
            if redirect_to == 'company_accounting':
                return redirect(url_for('company_accounting', company_id=existing.id))
            return redirect(url_for('index', tab='orders'))
            
        new_company = Company(name=company_name, is_active=True)
        db.session.add(new_company)
        db.session.commit()
        
        flash(f'تمت إضافة شركة "{new_company.name}" بنجاح! يمكنك الآن تسجيل تعاملاتها وحسابها.', 'success')
        if redirect_to == 'company_accounting':
            return redirect(url_for('company_accounting', company_id=new_company.id))
        return redirect(url_for('index', tab='orders'))
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء إضافة الشركة.', 'danger')
        return redirect(url_for('company_accounting'))

@app.route('/accounting/company', methods=['GET', 'POST'])
def company_accounting():
    companies = Company.query.filter(or_(Company.is_active == True, Company.is_active.is_(None))).order_by(Company.name).all()
    archived_companies = Company.query.filter(Company.is_active == False).order_by(Company.name).all()
    selected_company_id = request.args.get('company_id')
    selected_company = None
    orders = []
    
    company_debt = 0.0
    company_paid = 0.0
    company_balance = 0.0
    order_profits = 0.0
    manual_debt = 0.0
    manual_deduction = 0.0
    paid_sum_val = 0.0
    received_sum_val = 0.0
    transactions = []
    company_settlements = []
    
    if selected_company_id:
        selected_company = db.session.get(Company, int(selected_company_id)) if str(selected_company_id).isdigit() else None
        if selected_company:
            # 1. Total Debt (Owed to Company) = Sum(Collected - Shipping) for orders that are company_settled=True
            order_profits = db.session.query(
                db.func.sum(Order.collected_amount - Order.shipping_fee)
            ).filter_by(company_id=selected_company.id, company_settled=True).scalar() or 0.0
            
            # 1.5 Manual Debt Added to Company (علينا للشركة)
            manual_debt = db.session.query(
                db.func.sum(TreasuryTransaction.amount)
            ).filter_by(tx_type='إضافة_رصيد_لشركة', entity_id=selected_company.id).scalar() or 0.0

            # 1.6 Manual Debt Deducted from Company / Company Owes Us (لنا عند الشركة)
            manual_deduction = db.session.query(
                db.func.sum(TreasuryTransaction.amount)
            ).filter_by(tx_type='خصم_رصيد_من_شركة', entity_id=selected_company.id).scalar() or 0.0
            
            company_debt = order_profits + manual_debt - manual_deduction
            
            # 2. Total Paid to Company (Negative transactions in Treasury)
            paid_sum = db.session.query(
                db.func.sum(TreasuryTransaction.amount)
            ).filter_by(tx_type='صرف_لشركة', entity_id=selected_company.id).scalar() or 0.0
            paid_sum_val = abs(paid_sum)

            # 2.5 Total Received from Company (Positive transactions in Treasury)
            received_sum = db.session.query(
                db.func.sum(TreasuryTransaction.amount)
            ).filter_by(tx_type='تحصيل_من_شركة', entity_id=selected_company.id).scalar() or 0.0
            received_sum_val = received_sum
            
            company_paid = paid_sum_val - received_sum_val
            
            # 3. Current Balance (Positive: owed to company, Negative: owed by company to us)
            company_balance = company_debt - company_paid
            
            # Fetch transaction history for this company (payouts, collections, and manual debt adjustments)
            transactions = TreasuryTransaction.query.filter(
                TreasuryTransaction.entity_id == selected_company.id,
                TreasuryTransaction.tx_type.in_(['صرف_لشركة', 'تحصيل_من_شركة', 'إضافة_رصيد_لشركة', 'خصم_رصيد_من_شركة'])
            ).order_by(TreasuryTransaction.created_at.desc()).all()

            company_settlements = CompanySettlement.query.filter_by(
                company_id=selected_company.id
            ).order_by(CompanySettlement.settled_at.desc()).all()
            
            # 4. Fetch orders ready to be settled (Delivered, Partial, Returned with shipping)
            orders = Order.query.options(joinedload(Order.courier)).filter(
                Order.company_id == selected_company.id,
                Order.company_settled == False,
                Order.status.in_(['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع بشحن', 'مرتجع شركة', 'مرتجع شركة جزئي'])
            ).all()
            
            if request.method == 'POST':
                action = request.form.get('action')
                if action == 'settle':
                    settled_count = 0
                    for order in orders:
                        check = request.form.get(f'order_{order.id}')
                        if check == 'on':
                            order.company_settled = True
                            settled_count += 1
                    
                    if settled_count > 0:
                        db.session.commit()
                        flash(f'تم ترحيل {settled_count} أوردر لحساب الشركة بنجاح!', 'success')
                        return redirect(url_for('company_accounting', company_id=selected_company.id))

    return render_template(
        'company_accounting.html', 
        companies=companies, 
        archived_companies=archived_companies,
        selected_company=selected_company, 
        orders=orders,
        company_debt=company_debt,
        order_profits=order_profits,
        manual_debt=manual_debt,
        manual_deduction=manual_deduction,
        paid_sum_val=paid_sum_val,
        received_sum_val=received_sum_val,
        company_paid=company_paid,
        company_balance=company_balance,
        transactions=transactions,
        company_settlements=company_settlements
    )


@app.route('/accounting/company/<int:company_id>/archive', methods=['POST'])
@login_required
def archive_company(company_id):
    company = db.session.get(Company, company_id)
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
    if not company:
        if wants_json:
            return jsonify({'ok': False, 'error': 'الشركة غير موجودة.'}), 404
        flash('الشركة غير موجودة.', 'warning')
        return redirect(url_for('company_accounting'))

    company.is_active = False
    db.session.commit()
    if wants_json:
        return jsonify({'ok': True, 'id': company.id, 'name': company.name})
    flash(f'تم إخفاء الشركة ({company.name}) من القائمة. يمكنك استرجاعها في أي وقت من زر "الشركات المخفية".', 'info')
    return redirect(url_for('company_accounting'))


@app.route('/accounting/company/<int:company_id>/restore', methods=['POST'])
@login_required
def restore_company(company_id):
    company = db.session.get(Company, company_id)
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
    if not company:
        if wants_json:
            return jsonify({'ok': False, 'error': 'الشركة غير موجودة.'}), 404
        flash('الشركة غير موجودة.', 'warning')
        return redirect(url_for('company_accounting'))

    company.is_active = True
    db.session.commit()
    if wants_json:
        return jsonify({'ok': True, 'id': company.id, 'name': company.name})
    flash(f'تم استرجاع الشركة ({company.name}) إلى القائمة بنجاح.', 'success')
    return redirect(url_for('company_accounting', company_id=company.id))


def _format_collection_order_row(o, section):
    """Build standardized dict for a company collection sheet row (delivered, partial, or pending)."""
    cod_val = float(o.cod or 0.0)
    ship_val = float(o.shipping_fee or 0.0)
    coll_val = float(o.collected_amount) if o.collected_amount is not None else None
    status_val = o.status or ''

    if section == 'delivered':
        gross = coll_val if (coll_val is not None and coll_val > 0) else cod_val
        net = round(gross - ship_val, 2)
        status_disp = 'تم التوصيل'
    elif section == 'partial':
        actual_coll = coll_val if coll_val is not None else 0.0
        delivered_net = round(max(0.0, actual_coll - ship_val), 2)
        returned_goods = round(max(0.0, cod_val - actual_coll), 2)
        gross = actual_coll
        net = delivered_net
        status_disp = f"مرتجع / تسليم جزئي (الأصلي: {cod_val:g} | المُسلّم: {delivered_net:g} | المرتجع: {returned_goods:g})"
    else:
        # Pending order (مخزن / مع المندوب / مرتجع / مؤجل)
        gross = cod_val
        net = round(cod_val - ship_val, 2)
        if status_val == 'مع المندوب' and o.courier:
            status_disp = f"مع المندوب ({o.courier.name})"
        else:
            status_disp = status_val or 'مخزن'
        if status_val in ['مرتجع', 'مرتجع شركة']:
            if coll_val is not None and coll_val > 0 and (cod_val == 0 or coll_val < cod_val):
                status_disp = f"{status_val} (بتحصيل شحن: {coll_val:g})"
            elif coll_val is not None and coll_val == 0 and cod_val > 0 and ship_val > 0:
                status_disp = f"{status_val} (بتحصيل شحن: 0)"

    return {
        'order_id': o.id,
        'section': section,
        'tracking_number': o.tracking_number or '',
        'client_name': o.client_name or '',
        'phone': o.phone or '',
        'address': o.address or '',
        'content': o.content or '',
        'cod': round(gross, 2),
        'shipping_fee': round(ship_val, 2),
        'collected_amount': coll_val,
        'net_amount': net,
        'status': status_disp,
        'order_date': o.created_at.strftime('%Y-%m-%d') if o.created_at else ''
    }


def _get_company_collection_buckets(company_id, order_ids=None, order_dates=None):
    """Fetch uncollected delivered, uncollected partial, and active pending orders for a company."""
    base_uncollected = Order.query.options(joinedload(Order.courier)).filter(
        Order.company_id == company_id,
        Order.status.in_(['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع شركة جزئي']),
        or_(Order.company_collected == False, Order.company_collected.is_(None))
    )
    if order_ids:
        base_uncollected = base_uncollected.filter(Order.id.in_(order_ids))
    elif order_dates:
        date_conds = []
        for d_str in order_dates:
            try:
                d_start = datetime.strptime(d_str, '%Y-%m-%d')
                d_end = d_start.replace(hour=23, minute=59, second=59, microsecond=999999)
                date_conds.append(and_(Order.created_at >= d_start, Order.created_at <= d_end))
            except ValueError:
                pass
        if date_conds:
            base_uncollected = base_uncollected.filter(or_(*date_conds))

    uncollected = base_uncollected.order_by(Order.created_at.asc(), Order.id.asc()).all()
    delivered_orders = [o for o in uncollected if o.status == 'تم التوصيل']
    partial_orders = [o for o in uncollected if o.status in ('تسليم جزئي / مرتجع', 'مرتجع شركة جزئي')]

    # Active pending orders (القيد): مخزن، مع المندوب، مرتجع، مؤجل (excluding partial already listed above)
    pending_orders = Order.query.options(joinedload(Order.courier)).filter(
        Order.company_id == company_id,
        or_(Order.status.in_(['مخزن', 'مع المندوب', 'مرتجع', 'مرتجع بشحن', 'مؤجل']), Order.status.is_(None))
    ).order_by(Order.created_at.desc(), Order.id.desc()).all()

    return delivered_orders, partial_orders, pending_orders


def _build_company_collection_excel(company_name, delivered_rows, partial_rows, pending_rows, include_pending=True, settlement_id=None, settled_at=None):
    """Build a single-sheet RTL Excel file: Delivered -> Partial Delivery -> Collection Total -> Pending Orders."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = 'تحصيل وقيد'
    ws.views.sheetView[0].rightToLeft = True

    thin = Side(style='thin', color='CBD5E1')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal='center', vertical='center', wrap_text=True)
    right = Alignment(horizontal='right', vertical='center', wrap_text=True)

    title_fill = PatternFill(start_color='1E3A8A', end_color='1E3A8A', fill_type='solid')
    deliv_fill = PatternFill(start_color='15803D', end_color='15803D', fill_type='solid')
    partial_fill = PatternFill(start_color='B45309', end_color='B45309', fill_type='solid')
    total_fill = PatternFill(start_color='0F172A', end_color='0F172A', fill_type='solid')
    pending_fill = PatternFill(start_color='475569', end_color='475569', fill_type='solid')
    sub_fill = PatternFill(start_color='E2E8F0', end_color='E2E8F0', fill_type='solid')
    hdr_fill = PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid')

    white_bold = Font(name='Arial', size=11, bold=True, color='FFFFFF')
    title_font = Font(name='Arial', size=13, bold=True, color='FFFFFF')
    hdr_font = Font(name='Arial', size=10, bold=True, color='0F172A')
    body_font = Font(name='Arial', size=10, bold=False, color='1E293B')
    bold_font = Font(name='Arial', size=10, bold=True, color='0F172A')
    yellow_bold = Font(name='Arial', size=11, bold=True, color='FDE047')

    headers = [
        'م', 'رقم البوليصة', 'العميل', 'رقم التليفون', 'العنوان',
        'المنتج', 'الإجمالي بالشحن', 'الشحن', 'الصافي للشركة', 'الحالة', 'التاريخ'
    ]
    num_cols = len(headers)

    dt_str = (settled_at or datetime.now()).strftime('%Y-%m-%d %I:%M %p')
    title_txt = f"كشف تحصيل وقيد شركة: {company_name} — التاريخ: {dt_str}"
    if settlement_id:
        title_txt += f" (تقفيلة #{settlement_id})"

    row_idx = 1
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=num_cols)
    c_title = ws.cell(row=row_idx, column=1, value=title_txt)
    c_title.font = title_font
    c_title.fill = title_fill
    c_title.alignment = center
    ws.row_dimensions[row_idx].height = 28
    row_idx += 2

    def write_section(section_title, fill_obj, rows_list, subtotal_label):
        nonlocal row_idx
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=num_cols)
        sc = ws.cell(row=row_idx, column=1, value=f"{section_title} (العدد: {len(rows_list)})")
        sc.font = white_bold
        sc.fill = fill_obj
        sc.alignment = right
        ws.row_dimensions[row_idx].height = 24
        row_idx += 1

        for col_i, h in enumerate(headers, start=1):
            hc = ws.cell(row=row_idx, column=col_i, value=h)
            hc.font = hdr_font
            hc.fill = hdr_fill
            hc.alignment = center
            hc.border = border
        ws.row_dimensions[row_idx].height = 22
        row_idx += 1

        sum_cod = 0.0
        sum_ship = 0.0
        sum_net = 0.0
        for idx_r, r in enumerate(rows_list, start=1):
            cod_v = float(r.get('cod') or 0.0)
            ship_v = float(r.get('shipping_fee') or 0.0)
            net_v = float(r.get('net_amount') or 0.0)
            sum_cod += cod_v
            sum_ship += ship_v
            sum_net += net_v

            vals = [
                idx_r,
                r.get('tracking_number', ''),
                r.get('client_name', ''),
                r.get('phone', ''),
                r.get('address', ''),
                r.get('content', ''),
                round(cod_v, 2),
                round(ship_v, 2),
                round(net_v, 2),
                r.get('status', ''),
                r.get('order_date', '')
            ]
            for col_i, v in enumerate(vals, start=1):
                cell = ws.cell(row=row_idx, column=col_i, value=v)
                cell.font = bold_font if col_i == 9 else body_font
                cell.alignment = right if col_i in (3, 5, 6, 10) else center
                cell.border = border
            row_idx += 1

        sub_vals = [
            '', subtotal_label, '', '', '', f'العدد: {len(rows_list)}',
            round(sum_cod, 2), round(sum_ship, 2), round(sum_net, 2), '', ''
        ]
        for col_i, v in enumerate(sub_vals, start=1):
            cell = ws.cell(row=row_idx, column=col_i, value=v)
            cell.font = bold_font
            cell.fill = sub_fill
            cell.alignment = center
            cell.border = border
        ws.row_dimensions[row_idx].height = 22
        row_idx += 2
        return round(sum_cod, 2), round(sum_ship, 2), round(sum_net, 2)

    del_cod, del_ship, del_net = write_section('أولاً: تم التوصيل', deliv_fill, delivered_rows, 'إجمالي تم التوصيل')

    par_cod, par_ship, par_net = (0.0, 0.0, 0.0)
    if partial_rows:
        par_cod, par_ship, par_net = write_section('ثانياً: تسليم جزئي (مرتجع)', partial_fill, partial_rows, 'إجمالي التسليم الجزئي')

    # Grand Collection Total Row (Delivered + Partial)
    tot_count = len(delivered_rows) + len(partial_rows)
    tot_cod = round(del_cod + par_cod, 2)
    tot_ship = round(del_ship + par_ship, 2)
    tot_net = round(del_net + par_net, 2)

    grand_vals = [
        '', 'الإجمالي الكلي للتحصيل المطلوب للشركة', '', '', '', f'إجمالي الأوردرات: {tot_count}',
        tot_cod, tot_ship, tot_net, 'صافي مستحق للشركة', ''
    ]
    for col_i, v in enumerate(grand_vals, start=1):
        cell = ws.cell(row=row_idx, column=col_i, value=v)
        cell.font = yellow_bold if col_i == 9 else white_bold
        cell.fill = total_fill
        cell.alignment = center
        cell.border = border
    ws.row_dimensions[row_idx].height = 26
    row_idx += 2

    # Section 3 & 4: Pending Orders (القيد الجاري) + Returns (المرتجع) in the SAME worksheet right below!
    if include_pending and pending_rows:
        return_fill = PatternFill(start_color='B91C1C', end_color='B91C1C', fill_type='solid')
        in_progress_rows = [r for r in pending_rows if not str(r.get('status') or '').startswith('مرتجع')]
        returned_rows = [r for r in pending_rows if str(r.get('status') or '').startswith('مرتجع')]
        if in_progress_rows:
            write_section('ثالثاً: القيد الجاري (مخزن / مع المندوب / مؤجل)', pending_fill, in_progress_rows, 'إجمالي القيد الجاري')
        if returned_rows:
            write_section('رابعاً: المرتجع', return_fill, returned_rows, 'إجمالي المرتجع')

    col_widths = [6, 15, 20, 16, 28, 22, 16, 11, 16, 34, 13]
    for col_i, w in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_i)].width = w

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    safe_comp = re.sub(r'[\\/:*?"<>|]+', '_', company_name or 'شركة').strip()
    date_tag = (settled_at or datetime.now()).strftime('%Y%m%d')
    filename = f"تحصيل_وقيد_{safe_comp}_{date_tag}.xlsx"
    return output, filename


@app.route('/api/company_collection/preview', methods=['GET'])
@login_required
def api_company_collection_preview():
    company_id = request.args.get('company_id', type=int)
    if not company_id:
        return jsonify({'ok': False, 'error': 'يرجى اختيار الشركة أولاً.'}), 400
    company = db.session.get(Company, company_id)
    if not company:
        return jsonify({'ok': False, 'error': 'الشركة غير موجودة.'}), 404

    order_ids = _extract_order_ids_from_request()
    order_dates = _parse_multi_param(request.args, 'order_date')
    delivered_orders, partial_orders, pending_orders = _get_company_collection_buckets(
        company_id, order_ids=order_ids or None, order_dates=order_dates or None
    )

    del_rows = [_format_collection_order_row(o, 'delivered') for o in delivered_orders]
    par_rows = [_format_collection_order_row(o, 'partial') for o in partial_orders]
    pen_rows = [_format_collection_order_row(o, 'pending') for o in pending_orders]

    del_net = round(sum(r['net_amount'] for r in del_rows), 2)
    par_net = round(sum(r['net_amount'] for r in par_rows), 2)
    pen_net = round(sum(r['net_amount'] for r in pen_rows), 2)
    total_net = round(del_net + par_net, 2)

    return jsonify({
        'ok': True,
        'company_id': company.id,
        'company_name': company.name,
        'delivered_count': len(del_rows),
        'delivered_net': del_net,
        'partial_count': len(par_rows),
        'partial_net': par_net,
        'total_collection_count': len(del_rows) + len(par_rows),
        'total_net': total_net,
        'pending_count': len(pen_rows),
        'pending_net': pen_net,
        'scoped_to_selected': bool(order_ids),
        'scoped_dates': order_dates
    })


@app.route('/accounting/company/collection/export', methods=['GET', 'POST'])
@login_required
def export_company_collection_preview():
    company_id = request.values.get('company_id', type=int)
    if not company_id:
        flash('يرجى اختيار الشركة أولاً.', 'warning')
        return redirect(url_for('index', tab='orders'))
    company = db.session.get(Company, company_id)
    if not company:
        flash('الشركة غير موجودة.', 'danger')
        return redirect(url_for('index', tab='orders'))

    include_pending = request.values.get('include_pending', '1') != '0'
    order_ids = _extract_order_ids_from_request()
    order_dates = _parse_multi_param(request.values, 'order_date')
    delivered_orders, partial_orders, pending_orders = _get_company_collection_buckets(
        company_id, order_ids=order_ids or None, order_dates=order_dates or None
    )

    del_rows = [_format_collection_order_row(o, 'delivered') for o in delivered_orders]
    par_rows = [_format_collection_order_row(o, 'partial') for o in partial_orders]
    pen_rows = [_format_collection_order_row(o, 'pending') for o in pending_orders]

    output, filename = _build_company_collection_excel(
        company.name, del_rows, par_rows, pen_rows, include_pending=include_pending
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@app.route('/accounting/company/collection/close', methods=['POST'])
@login_required
def close_company_collection():
    company_id = request.form.get('company_id', type=int)
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
    if not company_id:
        if wants_json:
            return jsonify({'ok': False, 'error': 'يرجى اختيار الشركة أولاً.'}), 400
        flash('يرجى اختيار الشركة أولاً.', 'warning')
        return redirect(url_for('index', tab='orders'))

    company = db.session.get(Company, company_id)
    if not company:
        if wants_json:
            return jsonify({'ok': False, 'error': 'الشركة غير موجودة.'}), 404
        flash('الشركة غير موجودة.', 'danger')
        return redirect(url_for('index', tab='orders'))

    include_pending = request.form.get('include_pending', '1') != '0'
    notes = (request.form.get('notes') or '').strip()[:255] or None
    order_ids = _extract_order_ids_from_request()
    order_dates = _parse_multi_param(request.form, 'order_date')

    delivered_orders, partial_orders, pending_orders = _get_company_collection_buckets(
        company_id, order_ids=order_ids or None, order_dates=order_dates or None
    )

    if not delivered_orders and not partial_orders:
        msg = 'لا توجد أوردرات (تم التوصيل أو تسليم جزئي) غير محصّلة لهذه الشركة.'
        if wants_json:
            return jsonify({'ok': False, 'error': msg}), 400
        flash(msg, 'warning')
        return redirect(url_for('index', tab='orders', company_id=company_id))

    del_rows = [_format_collection_order_row(o, 'delivered') for o in delivered_orders]
    par_rows = [_format_collection_order_row(o, 'partial') for o in partial_orders]
    pen_rows = [_format_collection_order_row(o, 'pending') for o in pending_orders] if include_pending else []

    total_cod = round(sum(r['cod'] for r in del_rows) + sum(r['cod'] for r in par_rows), 2)
    total_ship = round(sum(r['shipping_fee'] for r in del_rows) + sum(r['shipping_fee'] for r in par_rows), 2)
    total_net = round(sum(r['net_amount'] for r in del_rows) + sum(r['net_amount'] for r in par_rows), 2)

    settlement = CompanySettlement(
        company_id=company.id,
        delivered_count=len(del_rows),
        partial_count=len(par_rows),
        pending_count=len(pen_rows),
        total_cod=total_cod,
        total_shipping=total_ship,
        total_net=total_net,
        notes=notes
    )
    db.session.add(settlement)
    db.session.flush()

    for r in (del_rows + par_rows + pen_rows):
        db.session.add(CompanySettlementOrder(
            settlement_id=settlement.id,
            order_id=r['order_id'],
            section=r['section'],
            tracking_number=r['tracking_number'],
            client_name=r['client_name'],
            phone=r['phone'],
            address=r['address'],
            content=r['content'],
            status=r['status'],
            cod=r['cod'],
            shipping_fee=r['shipping_fee'],
            collected_amount=r['collected_amount'],
            net_amount=r['net_amount'],
            order_date=r['order_date']
        ))

    # Mark ONLY delivered + partial orders as collected for the company (ZERO effect on treasury or company_settled!)
    for o in (delivered_orders + partial_orders):
        o.company_collected = True
        o.company_settlement_id = settlement.id

    db.session.commit()

    excel_url = url_for('export_company_settlement_excel', settlement_id=settlement.id)
    if wants_json:
        return jsonify({
            'ok': True,
            'settlement_id': settlement.id,
            'delivered_count': settlement.delivered_count,
            'partial_count': settlement.partial_count,
            'pending_count': settlement.pending_count,
            'total_net': settlement.total_net,
            'excel_url': excel_url
        })

    flash(f'تم تقفيل تحصيل {settlement.delivered_count + settlement.partial_count} أوردر لشركة "{company.name}" بصافي {total_net:,.2f} ج.م بنجاح (تقفيلة #{settlement.id}).', 'success')
    return redirect(url_for('company_accounting', company_id=company.id))


@app.route('/accounting/company/settlement/<int:settlement_id>/excel', methods=['GET'])
@login_required
def export_company_settlement_excel(settlement_id):
    settlement = db.session.get(CompanySettlement, settlement_id)
    if not settlement:
        flash('التقفيلة غير موجودة.', 'warning')
        return redirect(url_for('company_accounting'))

    items = CompanySettlementOrder.query.filter_by(settlement_id=settlement.id).order_by(CompanySettlementOrder.id.asc()).all()
    to_row = lambda it: {
        'tracking_number': it.tracking_number or '',
        'client_name': it.client_name or '',
        'phone': it.phone or '',
        'address': it.address or '',
        'content': it.content or '',
        'cod': float(it.cod or 0.0),
        'shipping_fee': float(it.shipping_fee or 0.0),
        'collected_amount': it.collected_amount,
        'net_amount': float(it.net_amount or 0.0),
        'status': it.status or '',
        'order_date': it.order_date or ''
    }
    del_rows = [to_row(it) for it in items if it.section == 'delivered']
    par_rows = [to_row(it) for it in items if it.section == 'partial']
    pen_rows = [to_row(it) for it in items if it.section == 'pending']

    comp_name = settlement.company.name if settlement.company else 'شركة'
    output, filename = _build_company_collection_excel(
        comp_name, del_rows, par_rows, pen_rows,
        include_pending=bool(pen_rows),
        settlement_id=settlement.id,
        settled_at=settlement.settled_at
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@app.route('/api/company_settlement/<int:settlement_id>', methods=['GET'])
@login_required
def api_company_settlement(settlement_id):
    settlement = db.session.get(CompanySettlement, settlement_id)
    if not settlement:
        return jsonify({'error': 'التقفيلة غير موجودة'}), 404
    items = CompanySettlementOrder.query.filter_by(settlement_id=settlement.id).order_by(CompanySettlementOrder.id.asc()).all()
    return jsonify({
        'id': settlement.id,
        'company_name': settlement.company.name if settlement.company else '',
        'settled_at': settlement.settled_at.strftime('%Y-%m-%d %I:%M %p') if settlement.settled_at else '',
        'delivered_count': settlement.delivered_count,
        'partial_count': settlement.partial_count,
        'pending_count': settlement.pending_count,
        'total_net': settlement.total_net,
        'notes': settlement.notes or '',
        'excel_url': url_for('export_company_settlement_excel', settlement_id=settlement.id),
        'items': [
            {
                'section': it.section,
                'tracking_number': it.tracking_number or '',
                'client_name': it.client_name or '',
                'phone': it.phone or '',
                'cod': float(it.cod or 0.0),
                'shipping_fee': float(it.shipping_fee or 0.0),
                'net_amount': float(it.net_amount or 0.0),
                'status': it.status or '',
                'order_date': it.order_date or ''
            }
            for it in items
        ]
    })


@app.route('/accounting/company/settlement/<int:settlement_id>/unclose', methods=['POST'])
@login_required
def unclose_company_settlement(settlement_id):
    settlement = db.session.get(CompanySettlement, settlement_id)
    if not settlement:
        flash('التقفيلة غير موجودة.', 'warning')
        return redirect(url_for('company_accounting'))

    company_id = settlement.company_id
    # Reset company_collected on linked orders (no effect on treasury or company_settled)
    Order.query.filter(Order.company_settlement_id == settlement.id).update(
        {Order.company_collected: False, Order.company_settlement_id: None},
        synchronize_session=False
    )
    db.session.delete(settlement)
    db.session.commit()
    flash(f'تم فك تقفيلة التحصيل #{settlement_id} وإرجاع الأوردرات لحالة "غير محصّل للشركة" بنجاح (بدون أي أثر على الخزينة).', 'info')
    return redirect(url_for('company_accounting', company_id=company_id))

@app.route('/api/company/<int:company_id>/pay', methods=['POST'])
def company_pay(company_id):
    try:
        amount = float(request.form.get('amount', 0))
        method = request.form.get('method', 'كاش')
        notes = request.form.get('notes', '')
        
        if amount > 0:
            # Payment TO company is a withdrawal from our treasury, so amount is negative!
            tx = TreasuryTransaction(
                amount=-amount,
                method=method,
                tx_type='صرف_لشركة',
                entity_id=company_id,
                notes=notes
            )
            db.session.add(tx)
            db.session.commit()
            flash(f'تم تسجيل سداد للشركة بمبلغ {amount:,.2f} ج.م ({method}) بنجاح!', 'success')
        else:
            flash('يجب إدخال مبلغ أكبر من الصفر', 'danger')
    except Exception as e:
        flash('حدث خطأ أثناء تسجيل الدفعة.', 'danger')
        
    return redirect(url_for('company_accounting', company_id=company_id))

@app.route('/api/company/<int:company_id>/receive', methods=['POST'])
def company_receive(company_id):
    try:
        amount = float(request.form.get('amount', 0))
        method = request.form.get('method', 'كاش')
        notes = request.form.get('notes', '')
        
        if amount > 0:
            # Collection FROM company is an addition to our treasury, so amount is positive!
            tx = TreasuryTransaction(
                amount=amount,
                method=method,
                tx_type='تحصيل_من_شركة',
                entity_id=company_id,
                notes=notes
            )
            db.session.add(tx)
            db.session.commit()
            flash(f'تم تسجيل تحصيل من الشركة بمبلغ {amount:,.2f} ج.م ({method}) إلى الخزينة بنجاح!', 'success')
        else:
            flash('يجب إدخال مبلغ أكبر من الصفر', 'danger')
    except Exception as e:
        flash('حدث خطأ أثناء تسجيل التحصيل.', 'danger')
        
    return redirect(url_for('company_accounting', company_id=company_id))

@app.route('/api/company/<int:company_id>/add_balance', methods=['POST'])
def company_add_balance(company_id):
    try:
        amount = float(request.form.get('amount', 0))
        balance_type = request.form.get('balance_type', 'credit_to_company')
        notes = request.form.get('notes', '')
        
        if amount > 0:
            if balance_type == 'debit_from_company':
                # مديونية على الشركة لصالحنا (لنا عندهم فلوس)
                tx = TreasuryTransaction(
                    amount=amount,
                    method='مديونية',
                    tx_type='خصم_رصيد_من_شركة',
                    entity_id=company_id,
                    notes=notes
                )
                flash(f'تم تسجيل مستحق لنا على الشركة بقيمة {amount:,.2f} ج.م بنجاح', 'success')
            else:
                # مديونية علينا للشركة
                tx = TreasuryTransaction(
                    amount=amount,
                    method='مديونية',
                    tx_type='إضافة_رصيد_لشركة',
                    entity_id=company_id,
                    notes=notes
                )
                flash(f'تمت إضافة مديونية بقيمة {amount:,.2f} ج.م لرصيد الشركة بنجاح', 'success')
            db.session.add(tx)
            db.session.commit()
        else:
            flash('يجب إدخال مبلغ أكبر من الصفر', 'danger')
    except Exception as e:
        flash('حدث خطأ أثناء تسجيل المعاملة.', 'danger')
        
    return redirect(url_for('company_accounting', company_id=company_id))

@app.route('/treasury/deposit', methods=['POST'])
@login_required
def treasury_deposit():
    try:
        amount = float(request.form.get('amount', 0))
        method = request.form.get('method', 'كاش')
        notes = request.form.get('notes', 'إيداع يدوي')
        
        if amount > 0:
            tx = TreasuryTransaction(
                amount=amount,
                method=method,
                tx_type='إيداع_يدوي',
                entity_id=None,
                notes=notes
            )
            db.session.add(tx)
            db.session.commit()
            flash(f'تم إيداع مبلغ {amount} ج.م في ({method}) بنجاح!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء تسجيل الإيداع.', 'danger')
        
    return redirect(url_for('index', tab='dashboard'))

@app.route('/treasury/expense', methods=['POST'])
@login_required
def treasury_expense():
    try:
        amount = float(request.form.get('amount', 0))
        notes = request.form.get('notes', 'مصروفات عامة').strip()
        
        if amount > 0:
            tx = TreasuryTransaction(
                amount=-amount,
                method='كاش',
                tx_type='مصروفات',
                entity_id=None,
                notes=notes or 'مصروفات عامة'
            )
            db.session.add(tx)
            db.session.commit()
            flash(f'تم تسجيل مصروفات بقيمة {amount:,.2f} ج.م وخصمها من الخزينة بنجاح!', 'success')
        else:
            flash('يجب إدخال مبلغ أكبر من الصفر.', 'danger')
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء تسجيل المصروفات.', 'danger')
        
    return redirect(url_for('index', tab='dashboard'))

@app.route('/treasury/withdraw_wallet', methods=['POST'])
@login_required
def treasury_withdraw_wallet():
    try:
        amount = float(request.form.get('amount', 0))
        notes = request.form.get('notes', 'سحب من المحفظة').strip()
        
        if amount > 0:
            tx = TreasuryTransaction(
                amount=-amount,
                method='تحويل',
                tx_type='سحب_محفظة',
                entity_id=None,
                notes=notes or 'سحب من المحفظة'
            )
            db.session.add(tx)
            db.session.commit()
            flash(f'تم سحب مبلغ {amount:,.2f} ج.م من المحفظة بنجاح!', 'success')
        else:
            flash('يجب إدخال مبلغ أكبر من الصفر.', 'danger')
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء تسجيل السحب من المحفظة.', 'danger')
        
    return redirect(url_for('index', tab='dashboard'))

@app.route('/treasury/reset_profit', methods=['POST'])
@login_required
def treasury_reset_profit():
    try:
        current_displayed_profit, total_earned, total_reset, orders_count, _ = get_company_profit_data()
        notes = (request.form.get('notes') or '').strip()

        if current_displayed_profit > 0 or orders_count > 0:
            arabic_months = {
                1: 'يناير', 2: 'فبراير', 3: 'مارس', 4: 'أبريل',
                5: 'مايو', 6: 'يونيو', 7: 'يوليو', 8: 'أغسطس',
                9: 'سبتمبر', 10: 'أكتوبر', 11: 'نوفمبر', 12: 'ديسمبر'
            }
            now = datetime.now()
            default_label = f"{arabic_months.get(now.month, now.month)} {now.year}"
            period_label = notes or default_label

            # 1. Save monthly/cycle summary into ProfitArchive
            archive = ProfitArchive(
                period_label=period_label[:120],
                orders_count=orders_count,
                profit_amount=current_displayed_profit,
                reset_at=now,
                notes=notes or f'تصفير أرباح {default_label} ({orders_count} شحنة)'
            )
            db.session.add(archive)

            # 2. Record audit entry in TreasuryTransaction (method='أرباح' does NOT affect cash/wallet)
            tx = TreasuryTransaction(
                amount=current_displayed_profit,
                method='أرباح',
                tx_type='تصفير_أرباح',
                entity_id=None,
                notes=f'{period_label} ({orders_count} شحنة)'[:200]
            )
            db.session.add(tx)

            # 3. Archive all currently settled orders & banked deleted-order profits so current cycle resets cleanly to 0!
            Order.query.filter(
                Order.courier_settled == True,
                or_(Order.profit_archived == False, Order.profit_archived.is_(None))
            ).update({Order.profit_archived: True}, synchronize_session=False)
            TreasuryTransaction.query.filter_by(tx_type='ربح_أوردر_محذوف').update(
                {TreasuryTransaction.tx_type: 'ربح_أوردر_محذوف_مؤرشف'}, synchronize_session=False
            )

            db.session.commit()
            flash(f'تم تصفير وحفظ أرباح الدورة ({period_label}): {orders_count} شحنة بأرباح {current_displayed_profit:,.2f} ج.م بنجاح! وبدأ العداد من صفر.', 'success')
        else:
            flash('الأرباح مصفرة بالفعل.', 'info')
    except Exception as e:
        db.session.rollback()
        flash('حدث خطأ أثناء تصفير الأرباح.', 'danger')
        
    return redirect(url_for('index', tab='dashboard'))

# --- Backwards Compatibility Routes for old URLs ---

@app.route('/orders')
def orders():
    return redirect(url_for('index', tab='orders'))

@app.route('/scan', methods=['GET'])
def scan_get():
    return redirect(url_for('index', tab='scan'))

@app.route('/upload', methods=['GET'])
def upload_get():
    return redirect(url_for('index'))

@app.route('/order/new', methods=['GET'])
def new_order_get():
    return redirect(url_for('index'))

@app.route('/export_excel/courier/<int:courier_id>', methods=['GET'])
@login_required
def export_courier_excel(courier_id):
    courier = Courier.query.get_or_404(courier_id)
    orders = Order.query.filter(
        Order.courier_id == courier_id,
        Order.courier_settled == False
    ).order_by(Order.id.desc()).all()
    
    data = []
    for o in orders:
        status_display = o.status
        if o.status == 'مع المندوب' and o.courier:
            status_display = f"مع المندوب ({o.courier.name})"
            
        data.append({
            'رقم البوليصة': o.tracking_number,
            'العميل': o.client_name,
            'رقم التليفون': o.phone,
            'المنطقة': o.region,
            'العنوان': o.address,
            'مبلغ التحصيل (COD)': o.cod,
            'الحالة': status_display,
            'الشركة': o.company.name if o.company else '',
            'المنتج': o.content or ''
        })
        
    df = pd.DataFrame(data)
    
    if not df.empty:
        totals = {
            'رقم البوليصة': 'الإجمالي',
            'العميل': '',
            'رقم التليفون': '',
            'المنطقة': '',
            'العنوان': '',
            'مبلغ التحصيل (COD)': df['مبلغ التحصيل (COD)'].sum(),
            'الحالة': '',
            'الشركة': '',
            'المنتج': f'عدد الأوردرات: {len(df)}'
        }
        df = pd.concat([df, pd.DataFrame([totals])], ignore_index=True)
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Orders')
        try:
            ws = writer.sheets['Orders']
            ws.views.sheetView[0].rightToLeft = True
        except Exception:
            pass
        
    output.seek(0)
    timestamp = datetime.now().strftime("%Y%m%d")
    filename = f"courier_{courier.name}_{timestamp}.xlsx"
    
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/accounting/courier', methods=['GET', 'POST'])
def courier_accounting():
    # Active couriers for main dropdown + archived/hidden couriers for restore modal
    couriers = Courier.query.filter(or_(Courier.is_active == True, Courier.is_active.is_(None))).order_by(Courier.name).all()
    archived_couriers = Courier.query.filter(Courier.is_active == False).order_by(Courier.name).all()
    open_order_rows = db.session.query(Order.courier_id, db.func.count(Order.id)).filter(
        Order.courier_id.isnot(None),
        Order.courier_settled == False,
        ~Order.status.in_(['مرتجع شركة', 'مرتجع شركة جزئي', 'مخزن'])
    ).group_by(Order.courier_id).all()
    courier_open_counts = {cid: int(cnt or 0) for cid, cnt in open_order_rows}
    selected_courier_id = request.args.get('courier_id')
    selected_courier = None
    orders = []
    
    total_cod = 0.0
    total_commission = 0.0
    transfers = 0.0
    net_cash = 0.0
    courier_balance = 0.0
    courier_account_txs = []
    
    settlements = []
    available_months = []
    selected_month = request.args.get('month', '')
    stats = {
        'total_orders': 0,
        'delivered_count': 0,
        'returned_count': 0,
        'courier_commission': 0.0,
        'company_profit': 0.0,
        'settlements_count': 0
    }
    
    if selected_courier_id:
        selected_courier = db.session.get(Courier, int(selected_courier_id)) if str(selected_courier_id).isdigit() else None
        if selected_courier:
            # Fetch orders that are NOT settled yet and actively with courier.
            orders = Order.query.options(joinedload(Order.company)).filter(
                Order.courier_id == selected_courier.id,
                Order.courier_settled == False,
                ~Order.status.in_(['مرتجع شركة', 'مرتجع شركة جزئي', 'مخزن'])
            ).all()
            
            if request.method == 'POST':
                action = request.form.get('action')
                if action == 'settle':
                    try:
                        transfers = float(request.form.get('transfers', 0))
                    except:
                        transfers = 0.0
                        
                    settled_count = 0
                    delivered_count = 0
                    returned_count = 0
                    batch_collected = 0.0
                    batch_fee = 0.0
                    batch_profit = 0.0
                    settled_orders = []
                    
                    for order in orders:
                        new_status = request.form.get(f'status_{order.id}')
                        if new_status and new_status != 'مع المندوب' and new_status != 'مؤجل':
                            if new_status == 'مرتجع_مخزن':
                                order.status = 'مخزن'
                                order.courier_id = None
                                order.collected_amount = None
                                order.courier_fee = None
                                order.courier_settled = True
                                settled_count += 1
                                returned_count += 1
                                settled_orders.append(order)
                            elif new_status in ['تم التوصيل', 'تسليم جزئي / مرتجع', 'مرتجع بشحن']:
                                order.status = 'مرتجع' if new_status == 'مرتجع بشحن' else new_status
                                try:
                                    order.collected_amount = float(request.form.get(f'collected_{order.id}', 0))
                                except:
                                    order.collected_amount = order.cod if new_status == 'تم التوصيل' else (order.shipping_fee if new_status == 'مرتجع بشحن' else 0)
                                try:
                                    order.courier_fee = float(request.form.get(f'courier_fee_{order.id}', 0))
                                except:
                                    order.courier_fee = 0.0
                                order.courier_settled = True
                                settled_count += 1
                                if new_status == 'مرتجع بشحن':
                                    returned_count += 1
                                    actual_ship_col = order.collected_amount if order.collected_amount is not None else (order.shipping_fee or 70.0)
                                    batch_profit += (actual_ship_col - (order.courier_fee or 0.0))
                                else:
                                    delivered_count += 1
                                    batch_profit += ((order.shipping_fee or 70.0) - (order.courier_fee or 0.0))
                                batch_collected += (order.collected_amount or 0.0)
                                batch_fee += (order.courier_fee or 0.0)
                                settled_orders.append(order)
                            elif new_status in ['مرتجع', 'مرتجع شركة']:
                                order.status = new_status
                                order.collected_amount = None
                                try:
                                    order.courier_fee = float(request.form.get(f'courier_fee_{order.id}', 0))
                                except:
                                    order.courier_fee = 0.0
                                order.courier_settled = True
                                settled_count += 1
                                returned_count += 1
                                batch_profit -= (order.courier_fee or 0.0)
                                batch_fee += (order.courier_fee or 0.0)
                                settled_orders.append(order)
                            
                    if settled_count > 0:
                        net_cash_settled = batch_collected - batch_fee
                        courier_prev_balance = get_courier_balance(selected_courier.id)
                        expected_cash = round(net_cash_settled - transfers - courier_prev_balance, 2)

                        actual_cash_raw = (request.form.get('actual_cash_received') or '').strip()
                        if actual_cash_raw != '':
                            try:
                                actual_cash = round(float(actual_cash_raw), 2)
                            except ValueError:
                                actual_cash = expected_cash
                        else:
                            actual_cash = expected_cash

                        balance_delta = round((transfers + actual_cash) - net_cash_settled, 2)
                        new_courier_balance = round(courier_prev_balance + balance_delta, 2)

                        note_parts = [f'تقفيل شيت مندوب ({settled_count} أوردر)']
                        if courier_prev_balance > 0:
                            note_parts.append(f'خصم تحويل سابق {courier_prev_balance:,.0f}')
                        elif courier_prev_balance < 0:
                            note_parts.append(f'شامل مديونية سابقة {abs(courier_prev_balance):,.0f}')
                        if new_courier_balance < 0:
                            note_parts.append(f'متبقي على المندوب {abs(new_courier_balance):,.0f}')
                        elif new_courier_balance > 0:
                            note_parts.append(f'رصيد متبقي للمندوب {new_courier_balance:,.0f}')

                        settlement = CourierSettlement(
                            courier_id=selected_courier.id,
                            settled_at=datetime.now(),
                            total_orders=settled_count,
                            delivered_count=delivered_count,
                            returned_count=returned_count,
                            total_cod=batch_collected,
                            courier_commission=batch_fee,
                            company_profit=batch_profit,
                            transfers=transfers,
                            net_cash=actual_cash,
                            notes=' | '.join(note_parts)[:250]
                        )
                        db.session.add(settlement)
                        db.session.flush()

                        for o in settled_orders:
                            o.courier_settlement_id = settlement.id
                            s_item = CourierSettlementOrder(
                                settlement_id=settlement.id,
                                order_id=o.id,
                                status=o.status,
                                collected_amount=o.collected_amount if o.collected_amount is not None else 0.0,
                                courier_fee=o.courier_fee if o.courier_fee is not None else 0.0,
                                shipping_fee=o.shipping_fee or 70.0,
                                cod=o.cod or 0.0
                            )
                            db.session.add(s_item)
                        
                        # Add treasury transactions strictly for money moving NOW (zero double-counting!)
                        if transfers > 0:
                            tx1 = TreasuryTransaction(amount=transfers, method='تحويل', tx_type='تحصيل_من_مندوب', entity_id=selected_courier.id, notes=f'تقفيل شيت مندوب ({settled_count} أوردر) - تسوية #{settlement.id}')
                            db.session.add(tx1)
                        if actual_cash > 0:
                            tx2 = TreasuryTransaction(amount=actual_cash, method='كاش', tx_type='تحصيل_من_مندوب', entity_id=selected_courier.id, notes=f'تقفيل شيت مندوب ({settled_count} أوردر) - تسوية #{settlement.id}')
                            db.session.add(tx2)
                        elif actual_cash < 0:
                            tx2 = TreasuryTransaction(amount=actual_cash, method='كاش', tx_type='صرف_لمندوب', entity_id=selected_courier.id, notes=f'صرف للمندوب عند تقفيل الشيت ({settled_count} أوردر) - تسوية #{settlement.id}')
                            db.session.add(tx2)

                        # Update courier account ledger if advance used, debt created, or debt cleared
                        if abs(balance_delta) >= 0.01:
                            if balance_delta < 0:
                                if courier_prev_balance > 0 and abs(balance_delta) <= courier_prev_balance + 0.01:
                                    l_type = 'تطبيق_تقفيل'
                                    l_note = f'خصم تحويل/دفعة سابقة في تسوية #{settlement.id}'
                                else:
                                    l_type = 'عجز_تقفيل'
                                    l_note = f'متبقي على المندوب / تسوية رصيد في تسوية #{settlement.id}'
                            else:
                                if courier_prev_balance < 0:
                                    l_type = 'سداد_مع_تقفيل'
                                    l_note = f'سداد مديونية سابقة ضمن تسوية #{settlement.id}'
                                else:
                                    l_type = 'فائض_تقفيل'
                                    l_note = f'زيادة مدفوعة في تسوية #{settlement.id}'
                            db.session.add(CourierAccountTx(
                                courier_id=selected_courier.id,
                                amount=balance_delta,
                                method='تسوية',
                                tx_type=l_type,
                                settlement_id=settlement.id,
                                notes=l_note
                            ))
                            
                        db.session.commit()
                        
                        msg = f'تم تقفيل {settled_count} أوردر بنجاح!'
                        if new_courier_balance < 0:
                            msg += f' (تم ترحيل متبقي على المندوب: {abs(new_courier_balance):,.2f} ج.م)'
                        elif new_courier_balance > 0:
                            msg += f' (يتبقى للمندوب رصيد مدفوع مقدماً: {new_courier_balance:,.2f} ج.م)'
                        flash(msg, 'success')
                        return redirect(url_for('courier_accounting', courier_id=selected_courier.id, subtab='history'))

            courier_balance = get_courier_balance(selected_courier.id)
            try:
                courier_account_txs = CourierAccountTx.query.filter_by(courier_id=selected_courier.id)\
                    .order_by(CourierAccountTx.created_at.desc(), CourierAccountTx.id.desc()).limit(30).all()
            except Exception:
                db.session.rollback()
                courier_account_txs = []

            # Fetch all historical settlements of this courier
            all_settlements = CourierSettlement.query.filter_by(courier_id=selected_courier.id).order_by(CourierSettlement.settled_at.desc()).all()
            
            # Build available months strictly from courier settlements
            arabic_months = {
                '01': 'يناير', '02': 'فبراير', '03': 'مارس', '04': 'أبريل',
                '05': 'مايو', '06': 'يونيو', '07': 'يوليو', '08': 'أغسطس',
                '09': 'سبتمبر', '10': 'أكتوبر', '11': 'نوفمبر', '12': 'ديسمبر'
            }
            month_set = set()
            for s in all_settlements:
                if s.settled_at:
                    month_set.add(s.settled_at.strftime('%Y-%m'))
            
            sorted_months = sorted(list(month_set), reverse=True)
            for m in sorted_months:
                y, mo = m.split('-')
                label = f"{arabic_months.get(mo, mo)} {y}"
                available_months.append({'value': m, 'label': label})

            # Filter settlements by month if selected
            if selected_month:
                filtered_settlements = [s for s in all_settlements if s.settled_at and s.settled_at.strftime('%Y-%m') == selected_month]
            else:
                filtered_settlements = all_settlements

            settlements = filtered_settlements

            # Stats start clean from zero based on settlements recorded in the system
            stats = {
                'delivered_count': sum(s.delivered_count for s in filtered_settlements),
                'returned_count': sum(s.returned_count for s in filtered_settlements),
                'courier_commission': sum(s.courier_commission for s in filtered_settlements),
                'company_profit': sum(s.company_profit for s in filtered_settlements),
                'total_orders': sum(s.total_orders for s in filtered_settlements),
                'settlements_count': len(filtered_settlements)
            }

    active_tab = request.args.get('subtab', 'history' if selected_month else 'account')

    return render_template(
        'courier_accounting.html', 
        couriers=couriers, 
        archived_couriers=archived_couriers,
        courier_open_counts=courier_open_counts,
        selected_courier=selected_courier, 
        orders=orders,
        total_cod=total_cod,
        total_commission=total_commission,
        transfers=transfers,
        net_cash=net_cash,
        settlements=settlements,
        available_months=available_months,
        selected_month=selected_month,
        stats=stats,
        active_tab=active_tab,
        courier_balance=courier_balance,
        courier_account_txs=courier_account_txs
    )


@app.route('/accounting/courier/<int:courier_id>/payment', methods=['POST'])
@login_required
def courier_record_payment(courier_id):
    courier = db.session.get(Courier, courier_id)
    if not courier:
        flash('المندوب غير موجود.', 'danger')
        return redirect(url_for('courier_accounting'))

    try:
        amount = round(float(request.form.get('amount', 0) or 0), 2)
    except ValueError:
        amount = 0.0

    method = (request.form.get('method') or 'تحويل').strip()
    if method not in ['كاش', 'تحويل']:
        method = 'تحويل'
    notes = (request.form.get('notes') or '').strip()

    if amount <= 0:
        flash('يرجى إدخال مبلغ صحيح أكبر من صفر.', 'danger')
        return redirect(url_for('courier_accounting', courier_id=courier_id))

    prev_bal = get_courier_balance(courier_id)
    label = 'سداد مديونية من المندوب' if prev_bal < 0 else 'تحويل / دفعة مقدمة من المندوب'
    full_note = f'{label} {courier.name}' + (f' - {notes}' if notes else '')

    t_tx = TreasuryTransaction(
        amount=amount,
        method=method,
        tx_type='دفعة_مندوب',
        entity_id=courier_id,
        notes=full_note[:200]
    )
    db.session.add(t_tx)
    db.session.flush()

    c_tx = CourierAccountTx(
        courier_id=courier_id,
        amount=amount,
        method=method,
        tx_type='دفعة_مندوب',
        treasury_tx_id=t_tx.id,
        notes=notes or label
    )
    db.session.add(c_tx)
    db.session.commit()

    method_txt = 'المحفظة (تحويل)' if method == 'تحويل' else 'الخزينة (كاش)'
    flash(f'تم تسجيل دفعة بمبلغ {amount:,.2f} ج.م من المندوب {courier.name} وإضافتها في {method_txt} بنجاح!', 'success')
    return redirect(url_for('courier_accounting', courier_id=courier_id))


@app.route('/accounting/courier/payment/<int:tx_id>/delete', methods=['POST'])
@login_required
def courier_delete_payment(tx_id):
    c_tx = db.session.get(CourierAccountTx, tx_id)
    if not c_tx:
        flash('العملية غير موجودة.', 'warning')
        return redirect(url_for('courier_accounting'))

    courier_id = c_tx.courier_id
    if c_tx.tx_type != 'دفعة_مندوب':
        flash('لا يمكن حذف حركات التسوية التلقائية من هنا.', 'warning')
        return redirect(url_for('courier_accounting', courier_id=courier_id))

    if c_tx.treasury_tx_id:
        t_tx = db.session.get(TreasuryTransaction, c_tx.treasury_tx_id)
        if t_tx:
            db.session.delete(t_tx)
    db.session.delete(c_tx)
    db.session.commit()
    flash('تم إلغاء الدفعة وعكس أثرها من الخزينة/المحفظة ورصيد المندوب بنجاح.', 'success')
    return redirect(url_for('courier_accounting', courier_id=courier_id))


@app.route('/accounting/courier/<int:courier_id>/archive', methods=['POST'])
@login_required
def archive_courier(courier_id):
    courier = db.session.get(Courier, courier_id)
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
    if not courier:
        if wants_json:
            return jsonify({'ok': False, 'error': 'المندوب غير موجود.'}), 404
        flash('المندوب غير موجود.', 'warning')
        return redirect(url_for('courier_accounting'))

    courier.is_active = False
    db.session.commit()
    if wants_json:
        return jsonify({'ok': True, 'id': courier.id, 'name': courier.name})
    flash(f'تم إخفاء المندوب ({courier.name}) من القائمة. يمكنك استرجاعه في أي وقت من زر "المناديب المخفيين".', 'info')
    return redirect(url_for('courier_accounting'))


@app.route('/accounting/courier/<int:courier_id>/restore', methods=['POST'])
@login_required
def restore_courier(courier_id):
    courier = db.session.get(Courier, courier_id)
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
    if not courier:
        if wants_json:
            return jsonify({'ok': False, 'error': 'المندوب غير موجود.'}), 404
        flash('المندوب غير موجود.', 'warning')
        return redirect(url_for('courier_accounting'))

    courier.is_active = True
    db.session.commit()
    if wants_json:
        return jsonify({'ok': True, 'id': courier.id, 'name': courier.name})
    flash(f'تم استرجاع المندوب ({courier.name}) إلى القائمة بنجاح.', 'success')
    return redirect(url_for('courier_accounting', courier_id=courier.id))

@app.route('/api/courier_settlement/<int:settlement_id>')
def api_courier_settlement(settlement_id):
    settlement = db.session.get(CourierSettlement, settlement_id)
    if not settlement:
        return jsonify({'error': 'Settlement not found'}), 404
        
    orders_data = []
    if settlement.settlement_items:
        for item in settlement.settlement_items:
            o = item.order
            orders_data.append({
                'id': o.id if o else item.order_id,
                'tracking_number': o.tracking_number if o else f'ORD-{item.order_id}',
                'client_name': (o.client_name if o else '') or '',
                'phone': (o.phone if o else '') or '',
                'address': (o.address if o else '') or '',
                'region': (o.region if o else '') or '',
                'cod': item.cod if item.cod is not None else (o.cod if o else 0.0),
                'status': item.status or (o.status if o else ''),
                'collected_amount': item.collected_amount if item.collected_amount is not None else 0.0,
                'courier_fee': item.courier_fee if item.courier_fee is not None else 0.0,
                'subtotal': ((item.collected_amount or 0.0) - (item.courier_fee or 0.0)),
                'shipping_fee': item.shipping_fee if item.shipping_fee is not None else (o.shipping_fee if o else 70.0),
                'company_name': (o.company.name if o and o.company else '')
            })
    else:
        for o in settlement.orders:
            orders_data.append({
                'id': o.id,
                'tracking_number': o.tracking_number,
                'client_name': o.client_name or '',
                'phone': o.phone or '',
                'address': o.address or '',
                'region': o.region or '',
                'cod': o.cod or 0.0,
                'status': o.status,
                'collected_amount': o.collected_amount if o.collected_amount is not None else 0.0,
                'courier_fee': o.courier_fee if o.courier_fee is not None else 0.0,
                'subtotal': ((o.collected_amount or 0.0) - (o.courier_fee or 0.0)),
                'shipping_fee': o.shipping_fee or 70.0,
                'company_name': o.company.name if o.company else ''
            })
        
    return jsonify({
        'id': settlement.id,
        'courier_name': settlement.courier.name if settlement.courier else '',
        'settled_at': settlement.settled_at.strftime('%Y-%m-%d %I:%M %p') if settlement.settled_at else '',
        'total_orders': settlement.total_orders,
        'delivered_count': settlement.delivered_count,
        'returned_count': settlement.returned_count,
        'total_cod': settlement.total_cod,
        'courier_commission': settlement.courier_commission,
        'company_profit': settlement.company_profit,
        'transfers': settlement.transfers,
        'net_cash': settlement.net_cash,
        'notes': settlement.notes or '',
        'orders': orders_data
    })

if __name__ == '__main__':
    app.run(debug=True)

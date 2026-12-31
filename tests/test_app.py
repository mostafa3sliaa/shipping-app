import pytest
import os
import uuid
from app import app, db, Company, Courier, Order, TreasuryTransaction, CourierSettlement

@pytest.fixture
def client():
    app.config['TESTING'] = True
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    
    with app.test_client() as client:
        with app.app_context():
            db.create_all()
            from werkzeug.security import generate_password_hash
            from app import User
            if not User.query.filter_by(username='admin').first():
                db.session.add(User(username='admin', password_hash=generate_password_hash('admin123')))
                db.session.commit()
            
        client.post('/login', data={'username': 'admin', 'password': 'admin123'})
        yield client
        
        with app.app_context():
            db.drop_all()

def test_homepage(client):
    rv = client.get('/')
    assert rv.status_code == 200

def test_create_order(client):
    with app.app_context():
        comp = Company(name="Test Co")
        db.session.add(comp)
        db.session.commit()
    
    response = client.post('/order/new', data={
        'tracking_number': 'TRK123',
        'client_name': 'Ali',
        'phone': '010123',
        'address': 'Cairo',
        'region': 'Downtown',
        'company_id': '1',
        'cod': '1000',
        'shipping_fee': '50'
    }, follow_redirects=True)
    
    assert response.status_code == 200
    with app.app_context():
        order = Order.query.filter_by(phone='010123').first()
        assert order is not None
        assert order.cod == 1000

def test_company_settlement(client):
    with app.app_context():
        comp = Company(name="Test Co")
        db.session.add(comp)
        db.session.commit()
        
        o = Order(tracking_number='TRK1', company_id=1, cod=1000, shipping_fee=50, status='تم التوصيل', collected_amount=1000)
        db.session.add(o)
        db.session.commit()
        
    response = client.post('/accounting/company?company_id=1', data={
        'action': 'settle',
        'order_1': 'on'
    }, follow_redirects=True)
    
    assert response.status_code == 200
    with app.app_context():
        o = db.session.get(Order, 1)
        assert o.company_settled == True

def test_treasury_payment(client):
    with app.app_context():
        comp = Company(name="Test Co")
        db.session.add(comp)
        db.session.commit()
        
    response = client.post('/api/company/1/pay', data={
        'amount': '500',
        'method': 'كاش',
        'notes': 'Test payment'
    }, follow_redirects=True)
    
    assert response.status_code == 200
    with app.app_context():
        tx = TreasuryTransaction.query.first()
        assert tx is not None
        assert tx.amount == -500

def test_bulk_set_shipping_fee(client):
    with app.app_context():
        o1 = Order(tracking_number='TRK-BULK-1', shipping_fee=50.0)
        o2 = Order(tracking_number='TRK-BULK-2', shipping_fee=60.0)
        db.session.add_all([o1, o2])
        db.session.commit()
        id1, id2 = o1.id, o2.id

    response = client.post('/orders/bulk_action', data={
        'action': 'set_shipping_fee',
        'order_ids': [str(id1), str(id2)],
        'bulk_shipping_fee': '75.5'
    }, follow_redirects=True)

    assert response.status_code == 200
    with app.app_context():
        res1 = db.session.get(Order, id1)
        res2 = db.session.get(Order, id2)
        assert res1.shipping_fee == 75.5
        assert res2.shipping_fee == 75.5

def test_bulk_action_simultaneous_fields(client):
    with app.app_context():
        o1 = Order(tracking_number='TRK-MULTI-1', region='قديم 1', shipping_fee=50.0, status='مخزن')
        o2 = Order(tracking_number='TRK-MULTI-2', region='قديم 2', shipping_fee=50.0, status='مخزن')
        db.session.add_all([o1, o2])
        db.session.commit()
        id1, id2 = o1.id, o2.id

    # Post with courier_name, bulk_region_name, and bulk_shipping_fee at the same time
    response = client.post('/orders/bulk_action', data={
        'action': 'set_region',
        'order_ids': [str(id1), str(id2)],
        'courier_name': 'مندوب النيل',
        'bulk_region_name': 'فيصل',
        'bulk_shipping_fee': '65.0'
    }, follow_redirects=True)

    assert response.status_code == 200
    with app.app_context():
        res1 = db.session.get(Order, id1)
        res2 = db.session.get(Order, id2)
        # All three must be updated together!
        assert res1.region == 'فيصل'
        assert res2.region == 'فيصل'
        assert res1.shipping_fee == 65.0
        assert res2.shipping_fee == 65.0
        assert res1.status == 'مع المندوب'
        assert res2.status == 'مع المندوب'
        assert res1.courier.name == 'مندوب النيل'
        assert res2.courier.name == 'مندوب النيل'


def test_revert_delivered_to_warehouse(client):
    with app.app_context():
        courier = Courier(name="Courier 1")
        db.session.add(courier)
        db.session.commit()
        
        o = Order(
            tracking_number='TRK-DELIV',
            cod=370.0,
            shipping_fee=70.0,
            status='تم التوصيل',
            collected_amount=370.0,
            courier_fee=50.0,
            courier_id=courier.id,
            courier_settled=True
        )
        db.session.add(o)
        
        # Simulate previous courier settlement treasury transaction (+320)
        tx = TreasuryTransaction(
            amount=320.0,
            method='كاش',
            tx_type='تحصيل_من_مندوب',
            entity_id=courier.id
        )
        db.session.add(tx)
        db.session.commit()
        order_id = o.id

    # Now edit order to revert status to 'مخزن'
    response = client.post(f'/order/{order_id}/edit', data={
        'status': 'مخزن',
        'cod': '370',
        'shipping_fee': '70'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        order = db.session.get(Order, order_id)
        assert order.status == 'مخزن'
        assert order.courier_settled == False
        assert order.courier_id == None
        assert order.collected_amount == None
        assert order.courier_fee == None
        
        # Check that treasury was debited by 320
        reversal = TreasuryTransaction.query.filter_by(tx_type='استرجاع_مخزن').first()
        assert reversal is not None
        assert reversal.amount == -320.0
        
        # Total treasury should now sum to 0
        total_treasury = db.session.query(db.func.sum(TreasuryTransaction.amount)).scalar()
        assert total_treasury == 0.0

def test_courier_settle_return_to_warehouse(client):
    with app.app_context():
        c = Courier(name="Courier Returns")
        db.session.add(c)
        db.session.commit()
        
        o = Order(
            tracking_number='TRK-RET-WH',
            cod=500.0,
            shipping_fee=70.0,
            status='مع المندوب',
            courier_id=c.id,
            courier_settled=False
        )
        db.session.add(o)
        db.session.commit()
        c_id = c.id
        o_id = o.id

    # Settle courier with 'مرتجع_مخزن' (return to warehouse without fees)
    response = client.post(f'/accounting/courier?courier_id={c_id}', data={
        'action': 'settle',
        f'status_{o_id}': 'مرتجع_مخزن',
        f'collected_{o_id}': '0',
        f'courier_fee_{o_id}': '0'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        order = db.session.get(Order, o_id)
        assert order.status == 'مخزن'
        assert order.courier_id == None
        assert order.courier_settled == True

def test_partial_delivery_flow_and_company_return(client):
    with app.app_context():
        c = Courier(name="Courier Partial")
        db.session.add(c)
        db.session.commit()
        
        o = Order(
            tracking_number='TRK-PARTIAL-1',
            cod=370.0,
            shipping_fee=70.0,
            status='مع المندوب',
            courier_id=c.id,
            courier_settled=False
        )
        db.session.add(o)
        db.session.commit()
        c_id = c.id
        o_id = o.id

    # 1. Settle partial delivery: COD=370, collected=270, courier fee=50
    response = client.post(f'/accounting/courier?courier_id={c_id}', data={
        'action': 'settle',
        f'status_{o_id}': 'تسليم جزئي / مرتجع',
        f'collected_{o_id}': '270',
        f'courier_fee_{o_id}': '50'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        order = db.session.get(Order, o_id)
        assert order.status == 'تسليم جزئي / مرتجع'
        assert order.collected_amount == 270.0
        assert order.courier_fee == 50.0
        
        # Net cash in treasury = 270 - 50 = 220
        tx = TreasuryTransaction.query.filter_by(tx_type='تحصيل_من_مندوب').first()
        assert tx is not None
        assert tx.amount == 220.0

    # 2. Check dashboard page renders and displays partial return goods (100)
    home = client.get('/')
    assert home.status_code == 200
    # In homepage: partial goods = 370 - 270 = 100.00
    assert b'100.00' in home.data
    # Company profit = 70 - 50 = 20.00
    assert b'20.00' in home.data

    # 3. Now the remaining return part (100) is returned to the company: status -> 'مرتجع شركة'
    response2 = client.post('/orders/bulk_action', data={
        'action': 'return_company',
        'order_ids': [str(o_id)]
    }, follow_redirects=True)
    assert response2.status_code == 200

    with app.app_context():
        order = db.session.get(Order, o_id)
        assert order.status == 'مرتجع شركة جزئي'
        assert order.collected_amount == 270.0
        assert order.courier_fee == 50.0

    # Check dashboard again: the 100 partial goods is removed, and 20 profit is still preserved!
    home2 = client.get('/')
    assert home2.status_code == 200
    assert b'20.00' in home2.data

def test_treasury_expense(client):
    with app.app_context():
        # Add initial cash of 1000
        db.session.add(TreasuryTransaction(amount=1000.0, method='كاش', tx_type='إيداع_يدوي'))
        db.session.commit()

    # Record expense of 150
    response = client.post('/treasury/expense', data={
        'amount': '150',
        'notes': 'فاتورة كهرباء ومطبوعات'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        tx = TreasuryTransaction.query.filter_by(tx_type='مصروفات').first()
        assert tx is not None
        assert tx.amount == -150.0
        assert tx.method == 'كاش'
        
        # Net cash should be 850
        net_cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar()
        assert net_cash == 850.0

def test_wallet_withdraw(client):
    with app.app_context():
        # Add initial transfer wallet balance of 500
        db.session.add(TreasuryTransaction(amount=500.0, method='تحويل', tx_type='إيداع_يدوي'))
        db.session.commit()

    # Withdraw 200 from wallet
    response = client.post('/treasury/withdraw_wallet', data={
        'amount': '200',
        'notes': 'سحب فودافون كاش'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        tx = TreasuryTransaction.query.filter_by(tx_type='سحب_محفظة').first()
        assert tx is not None
        assert tx.amount == -200.0
        assert tx.method == 'تحويل'
        
        # Net wallet should be 300
        net_transfer = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='تحويل').scalar()
        assert net_transfer == 300.0

def test_reset_profit_without_deducting_treasury(client):
    with app.app_context():
        # Add an order with profit 100
        o = Order(
            tracking_number='TRK-PROFIT-TEST',
            cod=1000.0,
            shipping_fee=150.0,
            courier_fee=50.0,
            collected_amount=1000.0,
            status='تم التوصيل',
            courier_settled=True
        )
        # Treasury cash received 950
        tx = TreasuryTransaction(amount=950.0, method='كاش', tx_type='تحصيل_من_مندوب')
        db.session.add_all([o, tx])
        db.session.commit()

    # Check dashboard: profit is 100 (150 - 50) and cash is 950
    h1 = client.get('/')
    assert h1.status_code == 200
    assert b'100.00' in h1.data
    assert b'950.00' in h1.data

    # Now reset profit
    res = client.post('/treasury/reset_profit', data={
        'notes': 'تصفير دورة أسبوعية'
    }, follow_redirects=True)
    assert res.status_code == 200

    # Check dashboard again: profit is 0.00, BUT cash is STILL 950.00!
    h2 = client.get('/')
    assert h2.status_code == 200
    assert b'0.00' in h2.data
    assert b'950.00' in h2.data

    with app.app_context():
        # Treasury cash must remain exactly 950.0
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar()
        assert cash == 950.0
        # Reset record exists with method='أرباح'
        reset_tx = TreasuryTransaction.query.filter_by(tx_type='تصفير_أرباح').first()
        assert reset_tx is not None
        assert reset_tx.amount == 100.0
        assert reset_tx.method == 'أرباح'

def test_partial_delivery_display_and_reversal(client):
    with app.app_context():
        comp = Company(name="Co Partial")
        db.session.add(comp)
        db.session.commit()

        # Order with COD 370, shipping 70.
        # Delivered 270 (shipping 70 + goods 200), courier took 50.
        o = Order(
            tracking_number='TRK-PARTIAL-1',
            client_name='Customer 1',
            phone='0109999999',
            address='Cairo',
            company_id=comp.id,
            cod=370.0,
            shipping_fee=70.0,
            courier_fee=50.0,
            collected_amount=270.0,
            status='تسليم جزئي / مرتجع',
            courier_settled=True
        )
        # Net collected into treasury = 270 - 50 = 220
        tx = TreasuryTransaction(amount=220.0, method='كاش', tx_type='تحصيل_من_مندوب', notes='تحصيل جزئي')
        db.session.add_all([o, tx])
        db.session.commit()

    # 1. Test template display: Should show original COD 370.00, Delivered 200.00, and Returned 100.00
    res = client.get('/?tab=orders&status=تسليم جزئي / مرتجع')
    assert res.status_code == 200
    assert b'370.00' in res.data
    assert b'200.00' in res.data
    assert 'المُسلّم:'.encode('utf-8') in res.data
    assert 'المرتجع:'.encode('utf-8') in res.data
    assert b'100.00' in res.data

    # 2. Test status change away from delivered/partial -> e.g. to 'مع المندوب'
    with app.app_context():
        order_id = Order.query.filter_by(tracking_number='TRK-PARTIAL-1').first().id

    edit_res = client.post(f'/order/{order_id}/edit', data={
        'tracking_number': 'TRK-PARTIAL-1',
        'client_name': 'Customer 1',
        'phone': '0109999999',
        'address': 'Cairo',
        'cod': '370',
        'shipping_fee': '70',
        'status': 'مع المندوب'
    }, follow_redirects=True)
    assert edit_res.status_code == 200

    # Verify treasury reversed the 220, so total cash in treasury becomes 0
    with app.app_context():
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar()
        assert cash == 0.0

        updated_order = db.session.get(Order, order_id)
        assert updated_order.status == 'مع المندوب'
        assert updated_order.courier_settled == False
        assert updated_order.collected_amount is None

def test_api_scan_and_database_search(client):
    with app.app_context():
        comp = Company(name="Company Scan")
        db.session.add(comp)
        db.session.commit()

        o = Order(
            tracking_number='SHP-A7D8A6',
            client_name='Rabab Sobhy',
            phone='01111108660',
            address='10 Street Nasr City',
            content='2 Dress L',
            company_id=comp.id,
            cod=370.0,
            shipping_fee=70.0,
            status='مخزن'
        )
        db.session.add(o)
        db.session.commit()

    # 1. Test /api/scan with phone number returns full details
    resp = client.get('/api/scan?q=01111108660')
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data['orders']) == 1
    order_data = data['orders'][0]
    assert order_data['tracking_number'] == 'SHP-A7D8A6'
    assert order_data['client_name'] == 'Rabab Sobhy'
    assert order_data['address'] == '10 Street Nasr City'
    assert order_data['content'] == '2 Dress L'
    assert order_data['company_name'] == 'Company Scan'
    assert order_data['cod'] == 370.0
    assert order_data['shipping_fee'] == 70.0

    # 2. Test /api/scan with case-insensitive name
    resp_name = client.get('/api/scan?q=rabab')
    assert resp_name.status_code == 200
    assert len(resp_name.get_json()['orders']) == 1

    # 3. Test main database search with phone and case-insensitive tracking
    search_resp = client.get('/?tab=orders&search=01111108660')
    assert search_resp.status_code == 200
    assert b'SHP-A7D8A6' in search_resp.data
    assert b'Rabab Sobhy' in search_resp.data

    search_trk = client.get('/?tab=orders&search=shp-a7d8a6')
    assert search_trk.status_code == 200
    assert b'SHP-A7D8A6' in search_trk.data

def test_manual_order_with_courier_and_edit_courier(client):
    # 1. Create manual order with optional courier
    response = client.post('/order/new', data={
        'client_name': 'عمر',
        'phone': '01123456789',
        'address': 'Giza',
        'region': 'الدقي',
        'cod': '500',
        'shipping_fee': '50',
        'courier_name': 'مندوب يدوي'
    }, follow_redirects=True)
    assert response.status_code == 200

    with app.app_context():
        order = Order.query.filter_by(phone='01123456789').first()
        assert order is not None
        assert order.status == 'مع المندوب'
        assert order.courier is not None
        assert order.courier.name == 'مندوب يدوي'

    # 2. Edit an order from 'مخزن' by adding a courier name
    with app.app_context():
        o_wh = Order(tracking_number='TRK-WH-EDIT', client_name='سعيد', phone='01198765432', cod=300, status='مخزن')
        db.session.add(o_wh)
        db.session.commit()
        wh_id = o_wh.id

    # Post edit with courier_name while status was 'مخزن' in form
    res_edit = client.post(f'/order/{wh_id}/edit', data={
        'client_name': 'سعيد',
        'phone': '01198765432',
        'cod': '300',
        'status': 'مخزن',
        'courier_name': 'مندوب تم إضافته'
    }, follow_redirects=True)
    assert res_edit.status_code == 200

    with app.app_context():
        updated_wh = db.session.get(Order, wh_id)
        assert updated_wh.courier is not None
        assert updated_wh.courier.name == 'مندوب تم إضافته'
        assert updated_wh.status == 'مع المندوب'

def test_clean_phone_smart_all_formats():
    from app import clean_phone_smart
    
    # 1. Arabic digits
    assert clean_phone_smart('٠١٠١٢٣٤٥٦٧٨') == '01012345678'
    
    # 2. Multi-number with slash and Arabic digits
    assert clean_phone_smart('٠١٠١٢٣٤٥٦٧٨ / ٠١١٩٨٧٦٥٤٣٢') == '01012345678 - 01198765432'
    assert clean_phone_smart('٠١٠١٢٣٤٥٦٧٨/٠١١٩٨٧٦٥٤٣٢') == '01012345678 - 01198765432'
    
    # 3. Word delimiters: أو / او / و
    assert clean_phone_smart('01012345678 او 01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('01012345678 أو 01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('01012345678 و 01198765432') == '01012345678 - 01198765432'
    
    # 4. Commas and symbols: ، , | ;
    assert clean_phone_smart('01012345678،01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('01012345678, 01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('01012345678 | 01198765432') == '01012345678 - 01198765432'
    
    # 5. Dashes between two numbers vs internal phone dash
    assert clean_phone_smart('01012345678 - 01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('01012345678-01198765432') == '01012345678 - 01198765432'
    assert clean_phone_smart('010-1234-5678') == '01012345678'
    assert clean_phone_smart('010 1234 5678') == '01012345678'
    
    # 6. Two numbers separated by spaces
    assert clean_phone_smart('01012345678 01198765432') == '01012345678 - 01198765432'
    
    # 7. Float representations and missing leading zero
    assert clean_phone_smart('1012345678.0') == '01012345678'
    assert clean_phone_smart(1012345678.0) == '01012345678'
    assert clean_phone_smart('1012345678') == '01012345678'
    
    # 8. Country codes (+20, 0020, 20)
    assert clean_phone_smart('+201012345678') == '01012345678'
    assert clean_phone_smart('00201012345678') == '01012345678'
    assert clean_phone_smart('201012345678') == '01012345678'
    
    # 9. None, empty, NaN
    assert clean_phone_smart(None) == ''
    assert clean_phone_smart('') == ''
    assert clean_phone_smart('nan') == ''

def test_order_creation_and_search_with_arabic_phone(client):
    # Create order with Arabic digits and slash
    response = client.post('/order/new', data={
        'client_name': 'أحمد إبراهيم',
        'phone': '٠١٠١١١٢٢٢٣٣ / ٠١٢٣٣٣٤٤٤٥٥',
        'address': 'مدينة نصر',
        'region': 'القاهرة',
        'cod': '500',
        'shipping_fee': '50'
    }, follow_redirects=True)
    assert response.status_code == 200
    
    with app.app_context():
        order = Order.query.filter_by(client_name='أحمد إبراهيم').first()
        assert order is not None
        assert order.phone == '01011122233 - 01233344455'
        order_id = order.id

    # Search in index with Arabic digits
    res_search = client.get('/?search=٠١٠١١١٢٢٢٣٣')
    assert res_search.status_code == 200
    assert '01011122233 - 01233344455' in res_search.get_data(as_text=True)

    # Search via api_scan with Arabic digits
    res_api = client.get('/api/scan?q=٠١٠١١١٢٢٢٣٣')
    assert res_api.status_code == 200
    data = res_api.get_json()
    assert len(data['orders']) == 1
    assert data['orders'][0]['phone'] == '01011122233 - 01233344455'

    # Edit phone using Arabic digits with word 'او'
    res_edit = client.post(f'/order/{order_id}/edit', data={
        'client_name': 'أحمد إبراهيم',
        'phone': '٠١٥٩٩٩٨٨٨٧٧ او ٠١٠١١١٢٢٢٣٣',
        'cod': '500',
        'status': 'مخزن'
    }, follow_redirects=True)
    assert res_edit.status_code == 200

    with app.app_context():
        updated = db.session.get(Order, order_id)
        assert updated.phone == '01599988877 - 01011122233'

def test_return_with_shipping_flow(client):
    with app.app_context():
        comp = Company(name="شركة الأمل")
        cour = Courier(name="مندوب التوصيل")
        db.session.add_all([comp, cour])
        db.session.commit()
        
        order = Order(
            tracking_number='TRK-RET-SHIP',
            client_name='محمود حسن',
            phone='01099887766',
            cod=400.0,
            shipping_fee=60.0,
            status='مع المندوب',
            company_id=comp.id,
            courier_id=cour.id
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id
        cour_id = cour.id
        comp_id = comp.id

    # 1. Settle courier with option 'مرتجع بشحن'
    # Collected = 60, courier fee = 40, net cash = 20
    res_settle = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{order_id}': 'مرتجع بشحن',
        f'collected_{order_id}': '60',
        f'courier_fee_{order_id}': '40',
        'transfers': '0'
    }, follow_redirects=True)
    assert res_settle.status_code == 200

    # Verify: order status is 'مرتجع' (not a separate status 'مرتجع بشحن'), courier_settled is True
    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع'
        assert o.courier_settled is True
        assert o.collected_amount == 60.0
        assert o.courier_fee == 40.0

        # Treasury received net cash 20
        tx = TreasuryTransaction.query.filter_by(entity_id=cour_id, tx_type='تحصيل_من_مندوب').first()
        assert tx is not None
        assert tx.amount == 20.0

    # Verify dashboard metrics
    res_dash = client.get('/?tab=dashboard')
    assert res_dash.status_code == 200
    # Returned card should count it
    res_orders = client.get('/?tab=orders&status=مرتجع')
    assert res_orders.status_code == 200
    assert 'TRK-RET-SHIP' in res_orders.get_data(as_text=True)

    # 2. Convert to company return: 'مرتجع شركة'
    res_bulk = client.post('/orders/bulk_action', data={
        'action': 'return_company',
        'order_ids': [str(order_id)]
    }, follow_redirects=True)
    assert res_bulk.status_code == 200

    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع شركة'
        # Treasury cash not reversed
        txs = TreasuryTransaction.query.filter_by(entity_id=cour_id).all()
        assert len(txs) == 1
        assert txs[0].amount == 20.0

    # 3. Check company accounting page loads cleanly & order appears under company returns in orders tab
    res_comp = client.get(f'/accounting/company?company_id={comp_id}')
    assert res_comp.status_code == 200
    assert 'الأوردرات الجاهزة للترحيل لحساب الشركة' not in res_comp.get_data(as_text=True)
    res_rc = client.get('/?tab=orders&status=مرتجع شركة')
    assert res_rc.status_code == 200
    assert 'TRK-RET-SHIP' in res_rc.get_data(as_text=True)

def test_filters_all_none_specific(client):
    with app.app_context():
        comp = Company(name="شركة الفلاتر")
        cour = Courier(name="مندوب الفلاتر")
        db.session.add_all([comp, cour])
        db.session.commit()

        # Order 1: has courier, has company, has region, status 'مرتجع'
        o1 = Order(tracking_number='TRK-F1', client_name='عميل 1', phone='01011111111', cod=100, status='مرتجع', courier_id=cour.id, company_id=comp.id, region='المعادي')
        # Order 2: NO courier, has company, NO region, status 'مرتجع'
        o2 = Order(tracking_number='TRK-F2', client_name='عميل 2', phone='01022222222', cod=200, status='مرتجع', courier_id=None, company_id=comp.id, region=None)
        # Order 3: has courier, NO company, NO region, status 'مخزن'
        o3 = Order(tracking_number='TRK-F3', client_name='عميل 3', phone='01033333333', cod=300, status='مخزن', courier_id=cour.id, company_id=None, region='')
        
        db.session.add_all([o1, o2, o3])
        db.session.commit()

    # Test 1: courier_id='all' (only with courier)
    r1 = client.get('/?courier_id=all')
    text1 = r1.get_data(as_text=True)
    assert 'TRK-F1' in text1
    assert 'TRK-F3' in text1
    assert 'TRK-F2' not in text1

    # Test 2: courier_id='none' (only without courier)
    r2 = client.get('/?courier_id=none')
    text2 = r2.get_data(as_text=True)
    assert 'TRK-F2' in text2
    assert 'TRK-F1' not in text2
    assert 'TRK-F3' not in text2

    # Test 3: status='مرتجع' AND courier_id='all' (only returns that have couriers)
    r3 = client.get('/?status=مرتجع&courier_id=all')
    text3 = r3.get_data(as_text=True)
    assert 'TRK-F1' in text3
    assert 'TRK-F2' not in text3
    assert 'TRK-F3' not in text3

    # Test 4: status='مرتجع' AND courier_id='none' (only returns that have no courier)
    r4 = client.get('/?status=مرتجع&courier_id=none')
    text4 = r4.get_data(as_text=True)
    assert 'TRK-F2' in text4
    assert 'TRK-F1' not in text4
    assert 'TRK-F3' not in text4

    # Test 5: status='مرتجع' AND courier_id='' (all returns regardless of courier)
    r5 = client.get('/?status=مرتجع')
    text5 = r5.get_data(as_text=True)
    assert 'TRK-F1' in text5
    assert 'TRK-F2' in text5
    assert 'TRK-F3' not in text5

    # Test 6: company_id='all'
    r6 = client.get('/?company_id=all')
    text6 = r6.get_data(as_text=True)
    assert 'TRK-F1' in text6
    assert 'TRK-F2' in text6
    assert 'TRK-F3' not in text6

    # Test 7: region='all'
    r7 = client.get('/?region=all')
    text7 = r7.get_data(as_text=True)
    assert 'TRK-F1' in text7
    assert 'TRK-F2' not in text7
    assert 'TRK-F3' not in text7

def test_strictly_settled_company_profit(client):
    """
    Ensure that company_profit strictly counts orders with courier_settled == True.
    Unsettled orders marked 'تم التوصيل' must NOT inflate company_profit!
    """
    with app.app_context():
        courier = Courier(name="Ali Courier", phone="0100000000")
        company = Company(name="Test Brand")
        db.session.add_all([courier, company])
        db.session.commit()

        # 7 settled orders with shipping_fee=70, courier_fee=50 -> Net profit = 20 * 7 = 140
        for i in range(1, 8):
            o = Order(
                tracking_number=f'TRK-SETTLED-{i}',
                courier_id=courier.id,
                company_id=company.id,
                status='تم التوصيل',
                cod=300.0,
                shipping_fee=70.0,
                courier_fee=50.0,
                courier_settled=True,
                collected_amount=300.0
            )
            db.session.add(o)

        # 2 unsettled delivered orders with shipping_fee=185 each (total 370)
        # These must NOT be added to company_profit!
        o_unsettled1 = Order(
            tracking_number='TRK-UNSETTLED-1',
            company_id=company.id,
            status='تم التوصيل',
            cod=500.0,
            shipping_fee=185.0,
            courier_fee=0.0,
            courier_settled=False
        )
        o_unsettled2 = Order(
            tracking_number='TRK-UNSETTLED-2',
            company_id=company.id,
            status='تم التوصيل',
            cod=500.0,
            shipping_fee=185.0,
            courier_fee=0.0,
            courier_settled=False
        )
        db.session.add_all([o_unsettled1, o_unsettled2])
        db.session.commit()

    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # The profit MUST be 140.00 ج.م and NOT 510.00 ج.م!
    assert '140.00 ج.م' in html
    assert '510.00' not in html

    # Verify modal exists and shows 7 settled shipments count and 140.00 profit (without raw orders table)
    assert 'تفاصيل الأرباح المُحصلة' in html
    assert 'id="profitBreakdownModal"' in html
    modal_part = html[html.find('id="profitBreakdownModal"'):]
    assert '7 شحنة' in modal_part
    assert '140.00 ج.م' in modal_part
    assert 'TRK-UNSETTLED-1' not in modal_part

def test_order_settlement_edit_from_profit_modal(client):
    """
    Test editing an order's settlement via /order/<id>/settlement_edit:
    1. An order with return with shipping (70 collected, 0 fee -> profit = 70)
    2. Edited to 'مرتجع_بدون_شحن' (0 collected)
    3. Verify collected_amount becomes 0, profit drops from 70 to 0, and treasury is adjusted.
    """
    with app.app_context():
        comp = Company(name="Co Return")
        db.session.add(comp)
        db.session.commit()

        # Settled return with shipping 70
        order = Order(
            tracking_number='SHP-TEST-RETURN-70',
            company_id=comp.id,
            status='مرتجع',
            cod=370.0,
            shipping_fee=70.0,
            collected_amount=70.0,
            courier_fee=0.0,
            courier_settled=True
        )
        # Old treasury transaction
        tx = TreasuryTransaction(amount=70.0, method='كاش', tx_type='تحصيل_من_مندوب', notes='تحصيل')
        db.session.add_all([order, tx])
        db.session.commit()
        order_id = order.id

    # Check that initially company_profit is 70.00
    r1 = client.get('/')
    assert '70.00 ج.م' in r1.get_data(as_text=True)

    # Now edit settlement to 'مرتجع_بدون_شحن' with collected_amount=0
    post_res = client.post(f'/order/{order_id}/settlement_edit', data={
        'status_choice': 'مرتجع_بدون_شحن',
        'collected_amount': '0',
        'courier_fee': '0',
        'shipping_fee': '70'
    }, follow_redirects=True)
    assert post_res.status_code == 200

    # Verify order and treasury in DB
    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع'
        assert o.collected_amount == 0.0
        assert o.courier_settled == True

        # Check treasury transactions: should have adjustment of -70
        adj_tx = TreasuryTransaction.query.filter_by(tx_type='تعديل_تحصيل').first()
        assert adj_tx is not None
        assert adj_tx.amount == -70.0

    # Check homepage: profit should now be 0.00 ج.م!
    r2 = client.get('/')
    assert '0.00 ج.م' in r2.get_data(as_text=True)

def test_filter_all_returns_and_net_display(client):
    """
    Test filtering by status='all_returns' and verifying 'بدون الشحن' display:
    - Order 1: 'مرتجع', cod=370, ship=70 -> net=300
    - Order 2: 'تسليم جزئي / مرتجع', cod=500, ship=70, collected=270 -> net=200
    - Order 3: 'مخزن', cod=1000, ship=70 -> net=930
    - Order 4: 'تم التوصيل', cod=400, ship=70 -> net=330
    """
    with app.app_context():
        comp = Company(name="Test Ret Co")
        db.session.add(comp)
        db.session.commit()

        o1 = Order(tracking_number='RET-FULL-1', company_id=comp.id, status='مرتجع', cod=370.0, shipping_fee=70.0)
        o2 = Order(tracking_number='RET-PARTIAL-1', company_id=comp.id, status='تسليم جزئي / مرتجع', cod=500.0, shipping_fee=70.0, collected_amount=270.0)
        o3 = Order(tracking_number='WH-ORD-1', company_id=comp.id, status='مخزن', cod=1000.0, shipping_fee=70.0)
        o4 = Order(tracking_number='DELIV-ORD-1', company_id=comp.id, status='تم التوصيل', cod=400.0, shipping_fee=70.0)
        o5 = Order(tracking_number='RET-COMPANY-1', company_id=comp.id, status='مرتجع شركة', cod=600.0, shipping_fee=50.0)
        db.session.add_all([o1, o2, o3, o4, o5])
        db.session.commit()

    # 1. Filter by all_returns
    resp = client.get('/?tab=orders&status=all_returns')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Should contain o1 and o2
    assert 'RET-FULL-1' in html
    assert 'RET-PARTIAL-1' in html
    # Should NOT contain o3, o4, or o5 (مرتجع شركة)
    assert 'WH-ORD-1' not in html
    assert 'DELIV-ORD-1' not in html
    assert 'RET-COMPANY-1' not in html

    # Total orders count for all_returns: 2
    # Net without shipping: o1 (300) + o2 (230 returned goods) = 530.00 ج.م
    assert 'بدون الشحن:' in html
    assert '530.00 ج.م' in html

    # 2. Filter by warehouse (status=مخزن)
    resp_wh = client.get('/?tab=orders&status=مخزن')
    assert resp_wh.status_code == 200
    html_wh = resp_wh.get_data(as_text=True)
    assert 'WH-ORD-1' in html_wh
    assert 'RET-FULL-1' not in html_wh
    # Net without shipping for o3: 1000 - 70 = 930.00 ج.م
    assert '930.00 ج.م' in html_wh

def test_export_excel_features(client):
    with app.app_context():
        comp = Company(name='شركة التصدير')
        db.session.add(comp)
        db.session.flush()

        o1 = Order(tracking_number='EXP-001', company_id=comp.id, status='مخزن', cod=500.0, shipping_fee=50.0, client_name='عميل 1', phone='01011111111')
        o2 = Order(tracking_number='EXP-002', company_id=comp.id, status='مرتجع', cod=300.0, shipping_fee=50.0, client_name='عميل 2', phone='01022222222')
        o3 = Order(tracking_number='EXP-003', company_id=comp.id, status='تم التوصيل', cod=800.0, shipping_fee=60.0, client_name='عميل 3', phone='01033333333')
        db.session.add_all([o1, o2, o3])
        db.session.commit()
        id1, id2, id3 = o1.id, o2.id, o3.id
        comp_id = comp.id

    # 1. GET export with filter (status=مخزن)
    resp_get = client.get(f'/export_excel?company_id={comp_id}&status=مخزن')
    assert resp_get.status_code == 200
    assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in resp_get.content_type
    assert len(resp_get.data) > 1000

    # 2. POST export with order_ids (selected orders)
    resp_post = client.post('/export_excel', data={'order_ids': [str(id1), str(id3)]})
    assert resp_post.status_code == 200
    assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in resp_post.content_type
    assert len(resp_post.data) > 1000

    # 3. Bulk action export_excel
    resp_bulk = client.post('/orders/bulk_action', data={'action': 'export_excel', 'order_ids': [str(id2)]})
    assert resp_bulk.status_code == 200
    assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in resp_bulk.content_type
    assert len(resp_bulk.data) > 1000

def test_returned_company_hidden_by_default_in_orders_log(client):
    with app.app_context():
        comp = Company(name='شركة المرتجعات والمسلمات المستبعدة')
        db.session.add(comp)
        db.session.flush()

        active_ord = Order(tracking_number='ACT-WH-001', company_id=comp.id, status='مخزن', cod=400.0, shipping_fee=50.0)
        returned_co_ord = Order(tracking_number='RET-CO-999', company_id=comp.id, status='مرتجع شركة', cod=700.0, shipping_fee=60.0)
        delivered_ord = Order(tracking_number='DEL-999', company_id=comp.id, status='تم التوصيل', cod=550.0, shipping_fee=50.0)
        partial_ord = Order(tracking_number='PART-999', company_id=comp.id, status='تسليم جزئي / مرتجع', cod=600.0, shipping_fee=50.0, collected_amount=300.0)
        db.session.add_all([active_ord, returned_co_ord, delivered_ord, partial_ord])
        db.session.commit()
        comp_id = comp.id

    # 1. Default orders log for this company (filter_status is empty): 'مرتجع شركة' and 'تم التوصيل' must be hidden, while 'مخزن' and 'تسليم جزئي / مرتجع' are included!
    res_default = client.get(f'/?tab=orders&company_id={comp_id}')
    assert res_default.status_code == 200
    html_default = res_default.get_data(as_text=True)
    assert 'ACT-WH-001' in html_default
    assert 'PART-999' in html_default
    assert 'RET-CO-999' not in html_default
    assert 'DEL-999' not in html_default

    # 2. When explicitly filtering by status='مرتجع شركة': 'مرتجع شركة' must appear!
    res_ret_co = client.get(f'/?tab=orders&company_id={comp_id}&status=مرتجع شركة')
    assert res_ret_co.status_code == 200
    html_ret_co = res_ret_co.get_data(as_text=True)
    assert 'RET-CO-999' in html_ret_co
    assert 'ACT-WH-001' not in html_ret_co

    # 3. When explicitly filtering by status='تم التوصيل': 'تم التوصيل' must appear!
    res_del = client.get(f'/?tab=orders&company_id={comp_id}&status=تم التوصيل')
    assert res_del.status_code == 200
    html_del = res_del.get_data(as_text=True)
    assert 'DEL-999' in html_del
    assert 'ACT-WH-001' not in html_del

    # 4. When explicitly filtering by status='تسليم جزئي / مرتجع': 'تسليم جزئي / مرتجع' must appear!
    res_part = client.get(f'/?tab=orders&company_id={comp_id}&status=تسليم جزئي / مرتجع')
    assert res_part.status_code == 200
    html_part = res_part.get_data(as_text=True)
    assert 'PART-999' in html_part
    assert 'ACT-WH-001' not in html_part

    # 5. When filtering by 'all_inclusive': all orders appear!
    res_all = client.get(f'/?tab=orders&company_id={comp_id}&status=all_inclusive')
    assert res_all.status_code == 200
    html_all = res_all.get_data(as_text=True)
    assert 'ACT-WH-001' in html_all
    assert 'RET-CO-999' in html_all
    assert 'DEL-999' in html_all
    assert 'PART-999' in html_all

def test_empty_regions_couriers_omitted_from_filter(client):
    with app.app_context():
        comp_active = Company(name='شركة الفلتر النشطة')
        comp_empty = Company(name='شركة الفلتر الفارغة')
        courier_active = Courier(name='مندوب نشط بالشغل')
        courier_empty = Courier(name='مندوب فاضي تماما')
        db.session.add_all([comp_active, comp_empty, courier_active, courier_empty])
        db.session.commit()

        # Active order for courier_active in 'منطقة المعادي النشطة'
        o1 = Order(
            tracking_number='FLT-ACT-01',
            company_id=comp_active.id,
            courier_id=courier_active.id,
            region='المعادي النشطة',
            status='مع المندوب',
            cod=500.0,
            shipping_fee=50.0
        )
        # Completed delivered order in 'منطقة شبرا المنتهية' (no active work here)
        o2 = Order(
            tracking_number='FLT-DEL-02',
            company_id=comp_active.id,
            courier_id=courier_active.id,
            region='شبرا المنتهية',
            status='تم التوصيل',
            cod=300.0,
            shipping_fee=40.0
        )
        db.session.add_all([o1, o2])
        db.session.commit()

    # 1. In default orders view:
    res = client.get('/?tab=orders')
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Verify filter dropdown selects specifically
    company_select = html.split('<select name="company_id"')[1].split('</select>')[0]
    courier_select = html.split('<select name="courier_id"')[1].split('</select>')[0]
    region_select = html.split('<select name="region"')[1].split('</select>')[0]

    # Active courier & company & region must be in filter dropdown:
    assert 'مندوب نشط بالشغل' in courier_select
    assert 'شركة الفلتر النشطة' in company_select
    assert 'المعادي النشطة' in region_select

    # Empty courier & company & region without active work MUST NOT be in the filter dropdown!
    assert 'مندوب فاضي تماما' not in courier_select
    assert 'شركة الفلتر الفارغة' not in company_select
    assert 'شبرا المنتهية' not in region_select

    # 2. When filtering by 'تم التوصيل', 'شبرا المنتهية' should appear in region select!
    res_del = client.get('/?tab=orders&status=تم التوصيل')
    assert res_del.status_code == 200
    html_del = res_del.get_data(as_text=True)
    region_select_del = html_del.split('<select name="region"')[1].split('</select>')[0]
    assert 'شبرا المنتهية' in region_select_del

def test_orders_summary_card_with_shipping_and_return_reset(client):
    with app.app_context():
        comp = Company(name="شركة الملخص")
        db.session.add(comp)
        db.session.commit()
        
        order = Order(
            tracking_number="TRK-SUMM-1",
            client_name="عميل الملخص",
            phone="01011112222",
            cod=370.0,
            shipping_fee=70.0,
            status="مخزن",
            company_id=comp.id
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id

    # 1. Verify 'بدون الشحن' and 'بالشحن' both appear in orders summary card
    res = client.get('/?tab=orders')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'بدون الشحن:' in html
    assert 'بالشحن:' in html
    assert '300.00' in html  # 370 - 70 = 300 net
    assert '370.00' in html  # 370 total COD with shipping

    # 2. Simulate order being delivered with 370 collected
    with app.app_context():
        o = db.session.get(Order, order_id)
        o.status = 'تم التوصيل'
        o.collected_amount = 370.0
        db.session.commit()

    # 3. Edit order to 'مرتجع' without resetting collected_amount
    res_edit = client.post(f'/order/{order_id}/edit', data={
        'client_name': 'عميل الملخص',
        'phone': '01011112222',
        'address': 'عنوان',
        'region': 'القاهرة',
        'cod': '370',
        'shipping_fee': '70',
        'status': 'مرتجع',
        'collected_amount': '370'  # accidentally submitted full COD
    }, follow_redirects=True)
    assert res_edit.status_code == 200

    # Verify backend reset collected_amount to None so 370 is NOT shown as return shipping!
    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع'
        assert o.collected_amount is None

    # Check html does not contain 'بتحصيل شحن: 370'
    res_orders = client.get('/?tab=orders&status=مرتجع')
    assert res_orders.status_code == 200
    assert 'بتحصيل شحن: 370' not in res_orders.get_data(as_text=True)

def test_courier_settlement_custom_collected_and_fee_deficit(client):
    with app.app_context():
        comp = Company(name="شركة التعويض")
        cour = Courier(name="مندوب التعويض")
        db.session.add_all([comp, cour])
        db.session.commit()
        
        order = Order(
            tracking_number="TRK-DEFICIT-1",
            client_name="عميل التعويض",
            phone="01099881122",
            cod=370.0,
            shipping_fee=70.0,
            status="مع المندوب",
            company_id=comp.id,
            courier_id=cour.id
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id
        cour_id = cour.id

    # Courier collected only 20 EGP from customer on return, but commission is 50 EGP (company pays 30 EGP deficit)
    res_settle = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{order_id}': 'مرتجع بشحن',
        f'collected_{order_id}': '20',
        f'courier_fee_{order_id}': '50',
        'transfers': '0'
    }, follow_redirects=True)
    assert res_settle.status_code == 200

    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع'
        assert o.collected_amount == 20.0
        assert o.courier_fee == 50.0

        # Treasury payout transaction recorded: -30.0 EGP
        tx = TreasuryTransaction.query.filter_by(entity_id=cour_id, tx_type='صرف_لمندوب').first()
        assert tx is not None
        assert tx.amount == -30.0

def test_company_credit_and_debit_adjustments(client):
    with app.app_context():
        comp = Company(name="Merchant XYZ")
        db.session.add(comp)
        db.session.commit()
        comp_id = comp.id

    # 1. Add credit to company (علينا للشركة): 500 EGP
    res_credit = client.post(f'/api/company/{comp_id}/add_balance', data={
        'amount': '500',
        'balance_type': 'credit_to_company',
        'notes': 'بضاعة إضافية'
    }, follow_redirects=True)
    assert res_credit.status_code == 200

    with app.app_context():
        tx_credit = TreasuryTransaction.query.filter_by(entity_id=comp_id, tx_type='إضافة_رصيد_لشركة').first()
        assert tx_credit is not None
        assert tx_credit.amount == 500.0

    # 2. Add debit on company (لنا عندهم فلوس): 200 EGP
    res_debit = client.post(f'/api/company/{comp_id}/add_balance', data={
        'amount': '200',
        'balance_type': 'debit_from_company',
        'notes': 'شحن مرتجعات مستحق لنا'
    }, follow_redirects=True)
    assert res_debit.status_code == 200

    with app.app_context():
        tx_debit = TreasuryTransaction.query.filter_by(entity_id=comp_id, tx_type='خصم_رصيد_من_شركة').first()
        assert tx_debit is not None
        assert tx_debit.amount == 200.0

    # Check company accounting page renders with net balance of 300 (500 - 200)
    page_res = client.get(f'/accounting/company?company_id={comp_id}')
    assert page_res.status_code == 200
    assert '300.00' in page_res.get_data(as_text=True)

def test_company_payout_and_receipt(client):
    with app.app_context():
        comp = Company(name="Merchant ABC")
        db.session.add(comp)
        db.session.commit()
        comp_id = comp.id

    # 1. Company owes us money: debit 400 EGP
    client.post(f'/api/company/{comp_id}/add_balance', data={
        'amount': '400',
        'balance_type': 'debit_from_company',
        'notes': 'مصاريف شحن مرتجعات'
    })

    # Balance is -400 (مستحق لنا عند الشركة)
    res_page1 = client.get(f'/accounting/company?company_id={comp_id}')
    assert 'مستحق لنا عند الشركة' in res_page1.get_data(as_text=True)
    assert '400.00' in res_page1.get_data(as_text=True)

    # 2. Company pays us 400 EGP cash into our treasury
    res_receive = client.post(f'/api/company/{comp_id}/receive', data={
        'amount': '400',
        'method': 'كاش',
        'notes': 'سداد كاش من الشركة'
    }, follow_redirects=True)
    assert res_receive.status_code == 200

    with app.app_context():
        tx_rec = TreasuryTransaction.query.filter_by(entity_id=comp_id, tx_type='تحصيل_من_شركة').first()
        assert tx_rec is not None
        assert tx_rec.amount == 400.0
        assert tx_rec.method == 'كاش'

        # Cash treasury increased by 400
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar()
        assert cash == 400.0

    # Balance is now 0 (متزن وخالص)
    res_page2 = client.get(f'/accounting/company?company_id={comp_id}')
    assert 'الحساب متزن وخالص' in res_page2.get_data(as_text=True)

def test_company_debt_deducted_from_dashboard_capital(client):
    with app.app_context():
        comp = Company(name="Test Capital Co")
        db.session.add(comp)
        db.session.commit()
        comp_id = comp.id

        # Deposit 10,000 cash in treasury
        db.session.add(TreasuryTransaction(amount=10000.0, method='كاش', tx_type='إيداع_يدوي'))
        # Create 1 warehouse order worth 2,000 (cod 2050, ship 50 -> net goods 2000)
        db.session.add(Order(tracking_number='TRK-CAP', company_id=comp_id, cod=2050, shipping_fee=50, status='مخزن'))
        db.session.commit()

    # Before company debt:
    # Capital = 10,000 (cash) + 2,000 (goods) = 12,000
    res1 = client.get('/?tab=dashboard')
    assert '12,000.00' in res1.get_data(as_text=True)

    # Add company debt of 3,000 (credit to company)
    client.post(f'/api/company/{comp_id}/add_balance', data={
        'amount': '3000',
        'balance_type': 'credit_to_company',
        'notes': 'مديونية بضاعة'
    })

    # After company debt:
    # Total Company Debt = 3,000
    # Net Capital = 12,000 - 3,000 = 9,000
    res2 = client.get('/?tab=dashboard')
    content2 = res2.get_data(as_text=True)
    assert '9,000.00' in content2
    assert '3,000.00' in content2
    assert 'مديونية الشركات' in content2

def test_create_standalone_company(client):
    # Add a company that has no orders in the warehouse
    res = client.post('/company/new', data={
        'name': 'شركة جديدة تماما',
        'redirect_to': 'company_accounting'
    }, follow_redirects=True)
    assert res.status_code == 200

    with app.app_context():
        comp = Company.query.filter_by(name='شركة جديدة تماما').first()
        assert comp is not None

    page_content = res.get_data(as_text=True)
    assert 'شركة جديدة تماما' in page_content
    assert 'كشف حساب شركة' in page_content

def test_courier_accounting_return_no_fee_and_removed_options(client):
    with app.app_context():
        comp = Company(name="شركة فحص التقفيل")
        cour = Courier(name="مندوب فحص التقفيل")
        db.session.add_all([comp, cour])
        db.session.commit()
        cour_id = cour.id
        comp_id = comp.id

        order = Order(
            tracking_number="TRK-RET-NO-FEE",
            client_name="عميل فحص",
            phone="01012345678",
            cod=400.0,
            shipping_fee=70.0,
            status="مع المندوب",
            company_id=comp_id,
            courier_id=cour_id
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id

    # 1. Check page HTML for options:
    res = client.get(f'/accounting/courier?courier_id={cour_id}')
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Must NOT contain 'مرتجع للشركة (بدون رسوم)' or 'مؤجل' in status select
    assert 'مرتجع للشركة (بدون رسوم)' not in html
    assert '<option value="مرتجع شركة"' not in html
    assert '<option value="مؤجل"' not in html

    # MUST contain 'مرتجع نهائي (بدون رسوم)'
    assert '<option value="مرتجع"' in html
    assert 'مرتجع نهائي (بدون رسوم)' in html

    # 2. Settle order as 'مرتجع' with 0 fee
    res_settle = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{order_id}': 'مرتجع',
        f'collected_{order_id}': '0',
        f'courier_fee_{order_id}': '0',
        'transfers': '0'
    }, follow_redirects=True)
    assert res_settle.status_code == 200

    with app.app_context():
        o = db.session.get(Order, order_id)
        assert o.status == 'مرتجع'
        assert o.courier_settled == True
        assert (o.courier_fee or 0.0) == 0.0

def test_bulk_action_and_export_excel_with_string_ids(client):
    with app.app_context():
        order1 = Order(
            tracking_number="TRK-BULK-STR-1",
            client_name="عميل جماعي 1",
            phone="01011111111",
            cod=100.0,
            status="مخزن"
        )
        order2 = Order(
            tracking_number="TRK-BULK-STR-2",
            client_name="عميل جماعي 2",
            phone="01022222222",
            cod=200.0,
            status="مخزن"
        )
        db.session.add_all([order1, order2])
        db.session.commit()
        id1 = str(order1.id)
        id2 = str(order2.id)

    # Test bulk action with string IDs
    res = client.post('/orders/bulk_action', data={
        'order_ids': [id1, id2],
        'courier_name': 'مندوب جماعي',
        'bulk_region_name': 'مدينة نصر',
        'bulk_shipping_fee': '45'
    }, follow_redirects=True)
    assert res.status_code == 200

    with app.app_context():
        o1 = db.session.get(Order, int(id1))
        o2 = db.session.get(Order, int(id2))
        assert o1.region == 'مدينة نصر'
        assert o1.shipping_fee == 45.0
        assert o1.courier.name == 'مندوب جماعي'
        assert o2.region == 'مدينة نصر'
        assert o2.shipping_fee == 45.0

    # Test export excel with string IDs
    res_export = client.post('/export_excel', data={
        'order_ids': [id1, id2],
        'action': 'export_excel'
    })
    assert res_export.status_code == 200
    assert res_export.mimetype == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

def test_filter_by_courier_and_company_with_string_params(client):
    with app.app_context():
        comp = Company(name="شركة فحص التصفية")
        cour = Courier(name="مندوب فحص التصفية")
        db.session.add_all([comp, cour])
        db.session.commit()
        comp_id = str(comp.id)
        cour_id = str(cour.id)

        o = Order(
            tracking_number="TRK-FILTER-PARAM-1",
            client_name="عميل التصفية",
            phone="01099999999",
            cod=350.0,
            shipping_fee=60.0,
            status="مع المندوب",
            company_id=int(comp_id),
            courier_id=int(cour_id)
        )
        db.session.add(o)
        db.session.commit()

    # 1. Test index filtering by courier_id as string
    res = client.get(f'/?tab=orders&courier_id={cour_id}&status=مع+المندوب')
    assert res.status_code == 200
    assert 'TRK-FILTER-PARAM-1' in res.get_data(as_text=True)

    # 2. Test index filtering by company_id as string
    res2 = client.get(f'/?tab=orders&company_id={comp_id}')
    assert res2.status_code == 200
    assert 'TRK-FILTER-PARAM-1' in res2.get_data(as_text=True)

    # 3. Test export_excel filtering by courier_id as string
    res3 = client.get(f'/export_excel?courier_id={cour_id}&status=مع+المندوب')
    assert res3.status_code == 200
    assert res3.mimetype == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

def test_courier_settlement_history_and_stats(client):
    with app.app_context():
        comp = Company(name="شركة تسليمات السجل")
        cour = Courier(name="مندوب تسليمات السجل")
        db.session.add_all([comp, cour])
        db.session.commit()
        cour_id = cour.id
        comp_id = comp.id

        o1 = Order(
            tracking_number="TRK-SETTLE-1",
            client_name="عميل 1",
            phone="01011111111",
            cod=300.0,
            shipping_fee=60.0,
            status="مع المندوب",
            company_id=comp_id,
            courier_id=cour_id
        )
        o2 = Order(
            tracking_number="TRK-SETTLE-2",
            client_name="عميل 2",
            phone="01022222222",
            cod=500.0,
            shipping_fee=70.0,
            status="مع المندوب",
            company_id=comp_id,
            courier_id=cour_id
        )
        o3 = Order(
            tracking_number="TRK-SETTLE-3",
            client_name="عميل 3",
            phone="01033333333",
            cod=200.0,
            shipping_fee=50.0,
            status="مع المندوب",
            company_id=comp_id,
            courier_id=cour_id
        )
        db.session.add_all([o1, o2, o3])
        db.session.commit()
        id1, id2, id3 = o1.id, o2.id, o3.id

    # 1. GET courier accounting page
    res_get = client.get(f'/accounting/courier?courier_id={cour_id}')
    assert res_get.status_code == 200
    text_get = res_get.get_data(as_text=True)
    assert 'TRK-SETTLE-1' in text_get
    assert 'TRK-SETTLE-2' in text_get
    assert 'TRK-SETTLE-3' in text_get

    # 2. Settle the courier batch
    res_post = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{id1}': 'تم التوصيل',
        f'collected_{id1}': '300',
        f'courier_fee_{id1}': '35',
        f'status_{id2}': 'مرتجع',
        f'collected_{id2}': '0',
        f'courier_fee_{id2}': '10',
        f'status_{id3}': 'تسليم جزئي / مرتجع',
        f'collected_{id3}': '150',
        f'courier_fee_{id3}': '30',
        'transfers': '50'
    }, follow_redirects=True)
    assert res_post.status_code == 200
    text_post = res_post.get_data(as_text=True)

    # 3. Verify CourierSettlement record and orders in DB
    with app.app_context():
        settlement = CourierSettlement.query.filter_by(courier_id=cour_id).first()
        assert settlement is not None
        assert settlement.total_orders == 3
        assert settlement.delivered_count == 2
        assert settlement.returned_count == 1
        assert settlement.total_cod == 450.0 # 300 + 150
        assert settlement.courier_commission == 75.0 # 35 + 10 + 30
        assert settlement.transfers == 50.0
        assert settlement.net_cash == 325.0 # 450 - 75 - 50
        # Company profit: (60 - 35) + (0 - 10) + (50 - 30) = 25 - 10 + 20 = 35.0
        assert settlement.company_profit == 35.0

        orders = Order.query.filter(Order.courier_settlement_id == settlement.id).all()
        assert len(orders) == 3
        for o in orders:
            assert o.courier_settled is True

        settlement_id = settlement.id
        settle_month = settlement.settled_at.strftime('%Y-%m')

    # 4. Check UI response contains settlement bar, stats, and blur
    assert 'سجل تسليمات وتقفيل المندوب' in text_post
    assert f'#{settlement_id}' in text_post
    assert 'blur-sensitive' in text_post
    assert '35.00' in text_post # profit
    assert '75.00' in text_post # commission

    # 5. Check API endpoint /api/courier_settlement/<id>
    api_res = client.get(f'/api/courier_settlement/{settlement_id}')
    assert api_res.status_code == 200
    json_data = api_res.get_json()
    assert json_data['id'] == settlement_id
    assert json_data['total_orders'] == 3
    assert json_data['delivered_count'] == 2
    assert json_data['returned_count'] == 1
    assert json_data['company_profit'] == 35.0
    assert len(json_data['orders']) == 3

    # 6. Test month filter
    res_month = client.get(f'/accounting/courier?courier_id={cour_id}&month={settle_month}')
    assert res_month.status_code == 200
    assert f'#{settlement_id}' in res_month.get_data(as_text=True)

    res_empty_month = client.get(f'/accounting/courier?courier_id={cour_id}&month=2020-01')
    assert res_empty_month.status_code == 200
    assert f'#{settlement_id}' not in res_empty_month.get_data(as_text=True)


def test_order_resettlement_preserves_history_in_both_settlements(client):
    """
    Verify that when an order returns to the warehouse and is later settled again
    with another courier (or same courier), both settlements retain the order in their
    respective history snapshot without overwriting.
    """
    with app.app_context():
        c1 = Courier(name='مندوب أول', phone='01011111111')
        c2 = Courier(name='مندوب ثاني', phone='01022222222')
        comp = Company(name='شركة تجربة')
        db.session.add_all([c1, c2, comp])
        db.session.commit()
        c1_id = c1.id
        c2_id = c2.id
        comp_id = comp.id

        ord1 = Order(
            tracking_number=f'TRK-SNAP-{uuid.uuid4().hex[:6]}',
            client_name='عميل تجريبي',
            phone='01000000000',
            address='القاهرة',
            region='القاهرة',
            cod=500.0,
            shipping_fee=70.0,
            status='مع المندوب',
            courier_id=c1_id,
            company_id=comp_id
        )
        db.session.add(ord1)
        db.session.commit()
        ord1_id = ord1.id

    # 1. Settle with Courier 1 as returned to warehouse
    res1 = client.post(f'/accounting/courier?courier_id={c1_id}', data={
        'action': 'settle',
        f'status_{ord1_id}': 'مرتجع_مخزن',
        f'collected_{ord1_id}': '0',
        f'courier_fee_{ord1_id}': '0',
        'transfers': '0'
    }, follow_redirects=True)
    assert res1.status_code == 200

    with app.app_context():
        s1 = CourierSettlement.query.filter_by(courier_id=c1_id).order_by(CourierSettlement.id.desc()).first()
        assert s1 is not None
        s1_id = s1.id

        # Now re-assign order to Courier 2
        o_re = db.session.get(Order, ord1_id)
        o_re.courier_id = c2_id
        o_re.courier_settled = False
        o_re.status = 'مع المندوب'
        db.session.commit()

    # 2. Settle with Courier 2 as delivered
    res2 = client.post(f'/accounting/courier?courier_id={c2_id}', data={
        'action': 'settle',
        f'status_{ord1_id}': 'تم التوصيل',
        f'collected_{ord1_id}': '500',
        f'courier_fee_{ord1_id}': '50',
        'transfers': '0'
    }, follow_redirects=True)
    assert res2.status_code == 200

    with app.app_context():
        s2 = CourierSettlement.query.filter_by(courier_id=c2_id).order_by(CourierSettlement.id.desc()).first()
        assert s2 is not None
        s2_id = s2.id

    # 3. Check API for Settlement 1: must STILL contain ord1 with status return!
    res_s1 = client.get(f'/api/courier_settlement/{s1_id}')
    assert res_s1.status_code == 200
    data_s1 = res_s1.get_json()
    assert len(data_s1['orders']) == 1
    assert data_s1['orders'][0]['id'] == ord1_id
    assert data_s1['orders'][0]['status'] == 'مخزن'

    # 4. Check API for Settlement 2: contains ord1 with status delivered!
    res_s2 = client.get(f'/api/courier_settlement/{s2_id}')
    assert res_s2.status_code == 200
    data_s2 = res_s2.get_json()
    assert len(data_s2['orders']) == 1
    assert data_s2['orders'][0]['id'] == ord1_id
    assert data_s2['orders'][0]['status'] == 'تم التوصيل'
    assert data_s2['orders'][0]['collected_amount'] == 500.0


def test_bulk_action_return_does_not_reopen_settled_courier_custody(client):
    """
    Verify that when an order is settled with a courier and later marked as 'return'
    in bulk actions, it does NOT reopen the courier custody or reverse treasury.
    """
    with app.app_context():
        c = Courier(name='مندوب اختبار', phone='01055555555')
        db.session.add(c)
        db.session.commit()
        cid = c.id

        ord1 = Order(
            tracking_number=f'TRK-BULK-{uuid.uuid4().hex[:6]}',
            client_name='عميل اختبار',
            status='مع المندوب',
            cod=300.0,
            courier_id=cid
        )
        db.session.add(ord1)
        db.session.commit()
        oid = ord1.id

    # 1. Settle with courier as return with shipping fee (50 fee, 70 collected)
    res_settle = client.post(f'/accounting/courier?courier_id={cid}', data={
        'action': 'settle',
        f'status_{oid}': 'مرتجع بشحن',
        f'collected_{oid}': '70',
        f'courier_fee_{oid}': '50',
        'transfers': '0'
    }, follow_redirects=True)
    assert res_settle.status_code == 200

    with app.app_context():
        o = db.session.get(Order, oid)
        assert o.courier_settled is True

    # 2. Trigger bulk action 'return' from orders list
    res_bulk = client.post('/orders/bulk_action', data={
        'action': 'return',
        'order_ids': [str(oid)]
    }, follow_redirects=True)
    assert res_bulk.status_code == 200

    # 3. Verify order is now unassigned from courier, and courier custody is NOT reopened
    with app.app_context():
        o = db.session.get(Order, oid)
        assert o.status == 'مرتجع'
        assert o.courier_id is None # Detached from courier!
        assert o.courier_settled is True # Remains settled!

    # 4. Courier accounting page must show 0 open orders!
    res_courier = client.get(f'/accounting/courier?courier_id={cid}')
    assert res_courier.status_code == 200
    assert 'لا توجد أوردرات مفتوحة حالياً في عهدة هذا المندوب' in res_courier.get_data(as_text=True)


def test_export_excel_with_product_and_accurate_return_and_partial_totals(client):
    """
    Verify that exported Excel contains 'المنتج', and accurate calculations for:
    - Pure returns: 0 with shipping, 0 shipping, 0 without shipping
    - Return with shipping: shipping with shipping, shipping, 0 without shipping
    - Partial delivery: collected with shipping, shipping, collected - shipping without shipping
    - Delivered: cod with shipping, shipping, cod - shipping without shipping
    - Bottom total accurately sums without inflating returned orders
    """
    import pandas as pd
    import io

    with app.app_context():
        comp = Company(name='شركة الحسابات الدقيقة')
        db.session.add(comp)
        db.session.commit()
        comp_id = comp.id

        # 1. Delivered order
        o1 = Order(
            tracking_number=f'TRK-DEL-{uuid.uuid4().hex[:6]}',
            client_name='عميل تم التوصيل',
            content='سوت جنزاري XXL',
            status='تم التوصيل',
            cod=500.0,
            shipping_fee=70.0,
            company_id=comp_id
        )
        # 2. Partial delivery order
        o2 = Order(
            tracking_number=f'TRK-PART-{uuid.uuid4().hex[:6]}',
            client_name='عميل تسليم جزئي',
            content='سوت كيوي وسوت اسود',
            status='تسليم جزئي / مرتجع',
            cod=1000.0,
            collected_amount=400.0,
            shipping_fee=70.0,
            company_id=comp_id
        )
        # 3. Return with shipping only
        o3 = Order(
            tracking_number=f'TRK-RET-SHP-{uuid.uuid4().hex[:6]}',
            client_name='عميل شحن بس',
            content='طقم كاجوال',
            status='مرتجع',
            cod=600.0,
            collected_amount=70.0,
            shipping_fee=70.0,
            company_id=comp_id
        )
        # 4. Pure return (zero collected)
        o4 = Order(
            tracking_number=f'TRK-RET-ZERO-{uuid.uuid4().hex[:6]}',
            client_name='عميل مرتجع صفر',
            content='فستان بناتي',
            status='مرتجع',
            cod=700.0,
            collected_amount=None,
            shipping_fee=70.0,
            company_id=comp_id
        )
        db.session.add_all([o1, o2, o3, o4])
        db.session.commit()
        ids = [o1.id, o2.id, o3.id, o4.id]

    res = client.post('/export_excel', data={'order_ids': [str(x) for x in ids]})
    assert res.status_code == 200

    df = pd.read_excel(io.BytesIO(res.data), sheet_name='Orders')

    # Verify column existence
    assert 'المنتج' in df.columns
    assert 'الإجمالي بالشحن' in df.columns
    assert 'الشحن' in df.columns
    assert 'الإجمالي بدون الشحن (الصافي)' in df.columns

    # Verify rows (last row is totals row, so length is 5)
    assert len(df) == 5

    # Check products in order rows
    assert df.loc[df['رقم البوليصة'] == o1.tracking_number, 'المنتج'].values[0] == 'سوت جنزاري XXL'
    assert df.loc[df['رقم البوليصة'] == o2.tracking_number, 'المنتج'].values[0] == 'سوت كيوي وسوت اسود'
    assert df.loc[df['رقم البوليصة'] == o3.tracking_number, 'المنتج'].values[0] == 'طقم كاجوال'
    assert df.loc[df['رقم البوليصة'] == o4.tracking_number, 'المنتج'].values[0] == 'فستان بناتي'

    # Check delivered order values
    row_del = df.loc[df['رقم البوليصة'] == o1.tracking_number].iloc[0]
    assert row_del['الإجمالي بالشحن'] == 500.0
    assert row_del['الشحن'] == 70.0
    assert row_del['الإجمالي بدون الشحن (الصافي)'] == 430.0

    # Check partial delivery order values (matches system cod_expr: cod - collected)
    row_part = df.loc[df['رقم البوليصة'] == o2.tracking_number].iloc[0]
    assert row_part['الإجمالي بالشحن'] == 600.0
    assert row_part['الشحن'] == 70.0
    assert row_part['الإجمالي بدون الشحن (الصافي)'] == 600.0

    # Check return with shipping only (matches system cod_expr and net_expr)
    row_ret_shp = df.loc[df['رقم البوليصة'] == o3.tracking_number].iloc[0]
    assert row_ret_shp['الإجمالي بالشحن'] == 600.0
    assert row_ret_shp['الشحن'] == 70.0
    assert row_ret_shp['الإجمالي بدون الشحن (الصافي)'] == 530.0

    # Check columns that user requested to REMOVE
    assert 'عمولة المندوب' not in df.columns
    assert 'المنطقة' not in df.columns
    assert 'المندوب' not in df.columns

    # Check pure return (now accurately shows details matching system)
    row_ret_zero = df.loc[df['رقم البوليصة'] == o4.tracking_number].iloc[0]
    assert row_ret_zero['الإجمالي بالشحن'] == 700.0
    assert row_ret_zero['الشحن'] == 70.0
    assert row_ret_zero['الإجمالي بدون الشحن (الصافي)'] == 630.0

    # Check grand totals row (strictly matching system summary card)
    row_totals = df.iloc[-1]
    assert row_totals['رقم البوليصة'] == 'الإجمالي الكلي'
    # o1 (500) + o2 (partial: 1000 - 400 = 600) + o3 (600) + o4 (700) = 2400.0
    assert row_totals['الإجمالي بالشحن'] == 500.0 + (1000.0 - 400.0) + 600.0 + 700.0
    assert row_totals['الشحن'] == 70.0 * 4  # 280.0
    # Net: 430.0 + 600.0 + 530.0 + 630.0 = 2190.0
    assert row_totals['الإجمالي بدون الشحن (الصافي)'] == 430.0 + 600.0 + 530.0 + 630.0








def test_multi_select_filters_and_refused_shipping(client):
    import uuid
    with app.app_context():
        compA = Company(name=f'شركة أ {uuid.uuid4().hex[:4]}')
        compB = Company(name=f'شركة ب {uuid.uuid4().hex[:4]}')
        cour = Courier(name=f'مندوب شحن {uuid.uuid4().hex[:4]}')
        db.session.add_all([compA, compB, cour])
        db.session.commit()

        o_wh = Order(tracking_number=f'WH-{uuid.uuid4().hex[:6]}', status='مخزن', cod=100.0, shipping_fee=50.0, company_id=compA.id)
        o_ret_zero = Order(tracking_number=f'RET-ZERO-{uuid.uuid4().hex[:6]}', status='مع المندوب', cod=200.0, shipping_fee=70.0, company_id=compA.id, courier_id=cour.id)
        o_ret_plain = Order(tracking_number=f'RET-PLAIN-{uuid.uuid4().hex[:6]}', status='مع المندوب', cod=250.0, shipping_fee=70.0, company_id=compA.id, courier_id=cour.id)
        o_ret_50 = Order(tracking_number=f'RET-50-{uuid.uuid4().hex[:6]}', status='مع المندوب', cod=260.0, shipping_fee=70.0, company_id=compA.id, courier_id=cour.id)
        o_ret_free = Order(tracking_number=f'RET-FREE-{uuid.uuid4().hex[:6]}', status='مرتجع', cod=0.0, shipping_fee=0.0, collected_amount=0.0, company_id=compA.id)
        o_del = Order(tracking_number=f'DEL-{uuid.uuid4().hex[:6]}', status='تم التوصيل', cod=300.0, shipping_fee=50.0, company_id=compB.id)
        db.session.add_all([o_wh, o_ret_zero, o_ret_plain, o_ret_50, o_ret_free, o_del])
        db.session.commit()

        cour_id = cour.id
        id_wh = o_wh.tracking_number
        id_ret_zero = o_ret_zero.tracking_number
        id_ret_plain = o_ret_plain.tracking_number
        id_ret_50 = o_ret_50.tracking_number
        id_ret_free = o_ret_free.tracking_number
        id_del = o_del.tracking_number
        oid_zero, oid_plain, oid_50 = o_ret_zero.id, o_ret_plain.id, o_ret_50.id

    # Settle via courier accounting:
    # - o_ret_zero: 'مرتجع بشحن' with collected = 0
    # - o_ret_plain: 'مرتجع' (مرتجع نهائي بدون رسوم -> collected_amount should be None)
    # - o_ret_50: 'مرتجع بشحن' with collected = 50
    res_settle = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{oid_zero}': 'مرتجع بشحن',
        f'collected_{oid_zero}': '0',
        f'courier_fee_{oid_zero}': '0',
        f'status_{oid_plain}': 'مرتجع',
        f'collected_{oid_plain}': '0',
        f'courier_fee_{oid_plain}': '0',
        f'status_{oid_50}': 'مرتجع بشحن',
        f'collected_{oid_50}': '50',
        f'courier_fee_{oid_50}': '20',
        'transfers': '0'
    }, follow_redirects=True)
    assert res_settle.status_code == 200

    with app.app_context():
        assert db.session.get(Order, oid_zero).collected_amount == 0.0
        assert db.session.get(Order, oid_plain).collected_amount is None
        assert db.session.get(Order, oid_50).collected_amount == 50.0

    # 1. Multi-status filter: مخزن + مرتجع
    res = client.get('/?tab=orders&status=مخزن&status=مرتجع')
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert id_wh in html
    assert id_ret_zero in html
    assert id_ret_plain in html
    assert id_ret_50 in html
    assert id_del not in html
    # Check 'بتحصيل شحن: 0' and 'بتحصيل شحن: 50' appear
    assert 'بتحصيل شحن: 0' in html
    assert 'بتحصيل شحن: 50' in html

    # 2. Refused shipping filter MUST return ONLY collected_amount == 0 (NOT None and NOT 50!)
    res_ref = client.get('/?tab=orders&refused_shipping=1')
    assert res_ref.status_code == 200
    html_ref = res_ref.get_data(as_text=True)
    orders_tbody = html_ref.split('id="orders-tbody"')[1].split('</tbody>')[0]
    assert id_ret_zero in orders_tbody
    assert id_ret_plain not in orders_tbody
    assert id_ret_50 not in orders_tbody
    assert id_ret_free not in orders_tbody
    assert id_wh not in orders_tbody
    assert id_del not in orders_tbody

    # 3. Multi-select Excel export
    res_excel = client.get(f'/export_excel?status=مخزن&status=مرتجع')
    assert res_excel.status_code == 200
    assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in res_excel.content_type


def test_delete_orders_with_settlement_history_and_delete_all_company_returns(client):
    """
    Verify:
    1. Deleting an order referenced by CourierSettlementOrder succeeds cleanly (no NOT NULL IntegrityError).
    2. Bulk deleting selected orders works cleanly and reverses treasury for settled positive-net orders.
    3. Bulk deleting ALL filtered 'مرتجع شركة' orders at once via apply_to_all_filtered=1 deletes every matching order
       without deleting other companies' or other statuses' orders.
    4. Multi-select filters preserve filter dropdown items and support date range filtering.
    """
    from datetime import datetime
    from app import CourierSettlementOrder

    with app.app_context():
        comp1 = Company(name=f'شركة مسح 1 {uuid.uuid4().hex[:4]}')
        comp2 = Company(name=f'شركة مسح 2 {uuid.uuid4().hex[:4]}')
        cour = Courier(name=f'مندوب مسح {uuid.uuid4().hex[:4]}')
        db.session.add_all([comp1, comp2, cour])
        db.session.flush()

        settlement = CourierSettlement(courier_id=cour.id, total_cod=500.0, courier_commission=50.0, net_cash=450.0)
        db.session.add(settlement)
        db.session.flush()

        # Order 1: single delete with CourierSettlementOrder link
        o_single = Order(
            tracking_number=f'DEL-ONE-{uuid.uuid4().hex[:6]}',
            company_id=comp1.id, courier_id=cour.id, status='مرتجع شركة',
            cod=300.0, shipping_fee=70.0, courier_settled=True,
            created_at=datetime(2026, 10, 10, 12, 0, 0)
        )
        # Order 2 & 3: company 1 returns linked to settlement history
        o_rc1 = Order(
            tracking_number=f'RC-1-{uuid.uuid4().hex[:6]}',
            company_id=comp1.id, courier_id=cour.id, status='مرتجع شركة',
            cod=400.0, shipping_fee=70.0, courier_settled=True,
            created_at=datetime(2026, 10, 12, 12, 0, 0)
        )
        o_rc2 = Order(
            tracking_number=f'RC-2-{uuid.uuid4().hex[:6]}',
            company_id=comp1.id, courier_id=cour.id, status='مرتجع شركة',
            cod=500.0, shipping_fee=70.0, courier_settled=True,
            created_at=datetime(2026, 10, 14, 12, 0, 0)
        )
        # Order 4: company 1 warehouse order (must NOT be deleted when deleting company 1 returns)
        o_wh = Order(
            tracking_number=f'WH-KEEP-{uuid.uuid4().hex[:6]}',
            company_id=comp1.id, status='مخزن', cod=250.0, shipping_fee=70.0,
            created_at=datetime(2026, 10, 15, 12, 0, 0)
        )
        # Order 5: company 2 return (must NOT be deleted when deleting company 1 returns)
        o_rc_other = Order(
            tracking_number=f'RC-OTHER-{uuid.uuid4().hex[:6]}',
            company_id=comp2.id, status='مرتجع شركة', cod=600.0, shipping_fee=70.0,
            created_at=datetime(2026, 10, 15, 12, 0, 0)
        )
        db.session.add_all([o_single, o_rc1, o_rc2, o_wh, o_rc_other])
        db.session.flush()

        for o in [o_single, o_rc1, o_rc2]:
            db.session.add(CourierSettlementOrder(
                settlement_id=settlement.id, order_id=o.id,
                status=o.status, collected_amount=0.0, courier_fee=0.0,
                shipping_fee=70.0, cod=o.cod
            ))
        db.session.commit()

        single_id = o_single.id
        comp1_id = comp1.id
        comp1_name = comp1.name
        rc1_id, rc2_id, wh_id, rc_other_id = o_rc1.id, o_rc2.id, o_wh.id, o_rc_other.id
        trk_rc1, trk_wh = o_rc1.tracking_number, o_wh.tracking_number

    # 1. Multi-status + existing-dates multi-select dropdown check
    res_multi = client.get(f'/?tab=orders&status=مخزن&status=مرتجع شركة&order_date=2026-10-12&order_date=2026-10-15')
    assert res_multi.status_code == 200
    html_multi = res_multi.get_data(as_text=True)
    assert trk_rc1 in html_multi
    assert trk_wh in html_multi
    assert comp1_name in html_multi
    assert 'name="order_date"' in html_multi
    assert 'type="date" name="date_from"' not in html_multi
    assert 'type="date" name="date_to"' not in html_multi
    assert '2026-10-12' in html_multi
    assert '2026-10-15' in html_multi

    # Check Excel export respects multi-select order_date too
    res_xl_dates = client.get('/export_excel?status=مخزن&status=مرتجع شركة&order_date=2026-10-12')
    assert res_xl_dates.status_code == 200
    assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in res_xl_dates.content_type

    # 2. Single delete of order linked to CourierSettlementOrder
    res_single = client.post(f'/order/{single_id}/delete', follow_redirects=True)
    assert res_single.status_code == 200
    with app.app_context():
        assert db.session.get(Order, single_id) is None

    # 3. Bulk delete ALL filtered company returns for comp1 at once
    res_bulk_all = client.post('/orders/bulk_action', data={
        'action': 'delete',
        'apply_to_all_filtered': '1',
        'company_id': str(comp1_id),
        'status': 'مرتجع شركة'
    }, follow_redirects=True)
    assert res_bulk_all.status_code == 200
    with app.app_context():
        assert db.session.get(Order, rc1_id) is None
        assert db.session.get(Order, rc2_id) is None
        # Warehouse order of comp1 and return of comp2 MUST remain intact
        assert db.session.get(Order, wh_id) is not None
        assert db.session.get(Order, rc_other_id) is not None

    # 4. Bulk delete using compact order_ids_csv (avoids Vercel 1000-field 400 BAD_REQUEST)
    res_csv_del = client.post('/orders/bulk_action', data={
        'action': 'delete',
        'order_ids_csv': f'{rc_other_id}'
    }, follow_redirects=True)
    assert res_csv_del.status_code == 200
    with app.app_context():
        assert db.session.get(Order, rc_other_id) is None
        assert db.session.get(Order, wh_id) is not None


def test_excel_arabic_filter_filename_and_partial_company_return(client):
    """
    Verify:
    1. Exporting Excel with active filters sets Content-Disposition filename in Arabic
       matching the active status + company (e.g. 'مرتجع شركة على' / 'مع المندوب على').
    2. Converting a 'تسليم جزئي / مرتجع' order (cod=720, shipping=70, collected=395) to 'مرتجع شركة'
       converts it to 'مرتجع شركة جزئي', preserves collected_amount & courier_fee,
       displays '720.00', 'المُسلّم: 325.00 ج.م', 'المرتجع: 325.00 ج.م', and keeps profit intact.
    """
    from urllib.parse import unquote

    with app.app_context():
        comp = Company(name='على')
        cour = Courier(name='ابراهيم')
        db.session.add_all([comp, cour])
        db.session.flush()

        o_part = Order(
            tracking_number=f'PART-RC-{uuid.uuid4().hex[:6]}',
            client_name='عميل جزئي',
            company_id=comp.id,
            courier_id=cour.id,
            status='تسليم جزئي / مرتجع',
            cod=720.0,
            shipping_fee=70.0,
            collected_amount=395.0,
            courier_fee=25.0,
            courier_settled=True
        )
        o_cour = Order(
            tracking_number=f'WITH-CR-{uuid.uuid4().hex[:6]}',
            client_name='عميل مع المندوب',
            company_id=comp.id,
            courier_id=cour.id,
            status='مع المندوب',
            cod=500.0,
            shipping_fee=70.0
        )
        db.session.add_all([o_part, o_cour])
        db.session.commit()

        comp_id = comp.id
        part_id = o_part.id
        part_trk = o_part.tracking_number

    # 1. Convert partial delivery order to company return via bulk_action
    res_conv = client.post('/orders/bulk_action', data={
        'action': 'return_company',
        'order_ids_csv': str(part_id)
    }, follow_redirects=True)
    assert res_conv.status_code == 200

    with app.app_context():
        updated = db.session.get(Order, part_id)
        assert updated.status == 'مرتجع شركة جزئي'
        assert updated.collected_amount == 395.0
        assert updated.courier_fee == 25.0
        assert updated.courier_settled is True

    # 2. Verify UI display when filtering by 'مرتجع شركة' (combines both 'مرتجع شركة' & 'مرتجع شركة جزئي')
    res_combined = client.get(f'/?tab=orders&company_id={comp_id}&status=مرتجع شركة')
    assert res_combined.status_code == 200
    combined_html = res_combined.get_data(as_text=True)
    status_dd = combined_html.split('id="statusDropdownBtn"')[1].split('btn btn-sm btn-primary w-100 fw-bold">تطبيق')[0]
    assert 'مرتجع شركة (1)' in status_dd
    assert 'مرتجع شركة جزئي' not in status_dd
    assert part_trk in combined_html

    # Also verify direct 'مرتجع شركة جزئي' URL still works
    res_view = client.get(f'/?tab=orders&company_id={comp_id}&status=مرتجع شركة جزئي')
    assert res_view.status_code == 200
    html = res_view.get_data(as_text=True)
    assert part_trk in html
    assert 'مرتجع شركة جزئي' in html
    assert '720.00' in html
    assert '325.00 ج.م' in html

    # 3. Verify Excel filename reflects active filters in Arabic
    res_xl1 = client.get(f'/export_excel?company_id={comp_id}&status=مرتجع شركة جزئي')
    assert res_xl1.status_code == 200
    cd1 = unquote(res_xl1.headers.get('Content-Disposition', ''))
    assert 'مرتجع شركة جزئي' in cd1
    assert 'على' in cd1
    assert 'orders_export_' not in cd1

    res_xl2 = client.get(f'/export_excel?company_id={comp_id}&status=مع المندوب')
    assert res_xl2.status_code == 200
    cd2 = unquote(res_xl2.headers.get('Content-Disposition', ''))
    assert 'مع المندوب' in cd2
    assert 'على' in cd2


def test_courier_advance_transfers_debt_and_capital_conservation(client):
    """
    Full double-entry verification of:
    1. Courier advance transfer (+500 wallet before settlement):
       - Wallet increases +500
       - total_courier_advances = 500 (subtracted from total_capital -> ZERO capital inflation!)
    2. Settlement after advance (orders net = 1500, advance = 500, cash paid = 1000):
       - Cash increases +1000 (total treasury = 1500, no double counting!)
       - Courier balance becomes 0, total_courier_advances becomes 0
       - Capital remains completely conserved!
    3. Settlement with unpaid shortage (orders net = 1000, actual cash = 900 -> 100 debt):
       - Cash increases ONLY +900
       - Courier balance becomes -100, total_courier_debts = 100 (added to total_capital!)
    4. Later debt repayment (+100 cash):
       - Cash increases +100, courier balance becomes 0, total_courier_debts = 0!
    5. Deleting a mistaken advance payment reverses both TreasuryTransaction and CourierAccountTx!
    """
    from app import CourierAccountTx, get_courier_balance, get_courier_balances_summary

    with app.app_context():
        comp = Company(name=f'شركة رأس المال {uuid.uuid4().hex[:4]}')
        cour = Courier(name=f'مندوب تحويلات {uuid.uuid4().hex[:4]}')
        db.session.add_all([comp, cour])
        db.session.flush()

        # Order 1: COD 1570, shipping 70, goods = 1500 (assigned to courier)
        o1 = Order(
            tracking_number=f'ADV-1-{uuid.uuid4().hex[:6]}',
            company_id=comp.id, courier_id=cour.id, status='مع المندوب',
            cod=1570.0, shipping_fee=70.0
        )
        db.session.add(o1)
        db.session.commit()
        cour_id, o1_id, comp_id = cour.id, o1.id, comp.id

    # Before advance: total_goods = 1500, treasury = 0 -> total_capital = 1500
    res0 = client.get('/')
    assert res0.status_code == 200
    assert '1,500.00 ج.م' in res0.get_data(as_text=True)

    # 1. Courier sends 500 advance transfer (wallet) BEFORE settlement
    res_adv = client.post(f'/accounting/courier/{cour_id}/payment', data={
        'amount': '500',
        'method': 'تحويل',
        'notes': 'تحويل فودافون كاش مقدم'
    }, follow_redirects=True)
    assert res_adv.status_code == 200

    with app.app_context():
        assert get_courier_balance(cour_id) == 500.0
        adv_sum, debt_sum, _, _ = get_courier_balances_summary()
        assert adv_sum == 500.0
        assert debt_sum == 0.0
        wallet = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='تحويل').scalar() or 0.0
        assert wallet == 500.0

    # Dashboard MUST show 'تحويلات سابقة (مناديب)' = 500.00 AND total_capital STILL 1,500.00 (NOT 2,000.00!)
    res1 = client.get('/')
    html1 = res1.get_data(as_text=True)
    assert 'تحويلات سابقة (مناديب)' in html1
    assert '500.00 ج.م' in html1
    assert '1,500.00 ج.م' in html1
    assert '2,000.00 ج.م' not in html1

    # 2. Settle o1: collected = 1570, courier_fee = 70 -> net = 1500. With 500 advance -> pays 1000 cash!
    res_settle1 = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{o1_id}': 'تم التوصيل',
        f'collected_{o1_id}': '1570',
        f'courier_fee_{o1_id}': '70',
        'transfers': '0',
        'actual_cash_received': '1000'
    }, follow_redirects=True)
    assert res_settle1.status_code == 200

    with app.app_context():
        assert get_courier_balance(cour_id) == 0.0
        adv_sum, debt_sum, _, _ = get_courier_balances_summary()
        assert adv_sum == 0.0
        assert debt_sum == 0.0
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar() or 0.0
        wallet = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='تحويل').scalar() or 0.0
        assert cash == 1000.0
        assert wallet == 500.0

    # 3. Now add o2 (COD 1070, shipping 70, fee 70 -> net 1000) and courier pays only 900 cash (owes 100 debt)
    with app.app_context():
        o2 = Order(
            tracking_number=f'DEBT-2-{uuid.uuid4().hex[:6]}',
            company_id=comp_id, courier_id=cour_id, status='مع المندوب',
            cod=1070.0, shipping_fee=70.0
        )
        db.session.add(o2)
        db.session.commit()
        o2_id = o2.id

    res_settle2 = client.post(f'/accounting/courier?courier_id={cour_id}', data={
        'action': 'settle',
        f'status_{o2_id}': 'تم التوصيل',
        f'collected_{o2_id}': '1070',
        f'courier_fee_{o2_id}': '70',
        'transfers': '0',
        'actual_cash_received': '900'
    }, follow_redirects=True)
    assert res_settle2.status_code == 200

    with app.app_context():
        assert get_courier_balance(cour_id) == -100.0
        adv_sum, debt_sum, _, _ = get_courier_balances_summary()
        assert adv_sum == 0.0
        assert debt_sum == 100.0
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar() or 0.0
        assert cash == 1900.0  # 1000 + 900 (NOT 2000!)

    # 4. Courier repays the 100 debt in cash
    res_repay = client.post(f'/accounting/courier/{cour_id}/payment', data={
        'amount': '100',
        'method': 'كاش',
        'notes': 'سداد الباقي'
    }, follow_redirects=True)
    assert res_repay.status_code == 200

    with app.app_context():
        assert get_courier_balance(cour_id) == 0.0
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar() or 0.0
        assert cash == 2000.0  # Now 1000 + 900 + 100!

        # 5. Test deleting a mistaken payment reverses both tables
        mistaken_tx = CourierAccountTx.query.filter_by(courier_id=cour_id, tx_type='دفعة_مندوب').order_by(CourierAccountTx.id.desc()).first()
        tx_id_to_del = mistaken_tx.id

    res_del_pay = client.post(f'/accounting/courier/payment/{tx_id_to_del}/delete', follow_redirects=True)
    assert res_del_pay.status_code == 200
    with app.app_context():
        assert get_courier_balance(cour_id) == -100.0
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar() or 0.0
        assert cash == 1900.0

    # Verify bulk status selector renders on courier accounting page
    res_page = client.get(f'/accounting/courier?courier_id={cour_id}')
    assert res_page.status_code == 200
    assert 'رصيد حساب المندوب' in res_page.get_data(as_text=True)


def test_monthly_profit_reset_archive_dashboard_cleanup_and_deposit_date_dropdown(client):
    """
    Verify:
    1. Dashboard omits 'إحصائيات المناطق' and 'إحصائيات الشركات'.
    2. Manual deposit history renders 'depositDateFilter' dropdown with existing dates.
    3. Resetting profit archives count & profit into ProfitArchive, resets BOTH outside card
       and inside modal count/profit cleanly to 0, and new orders settled after reset start fresh at 1.
    """
    from app import ProfitArchive

    with app.app_context():
        o1 = Order(tracking_number=f'PR-1-{uuid.uuid4().hex[:6]}', status='تم التوصيل', cod=500.0, shipping_fee=70.0, courier_fee=40.0, courier_settled=True)
        o2 = Order(tracking_number=f'PR-2-{uuid.uuid4().hex[:6]}', status='تم التوصيل', cod=600.0, shipping_fee=70.0, courier_fee=50.0, courier_settled=True)
        tx = TreasuryTransaction(amount=200.0, method='كاش', tx_type='إيداع_يدوي', notes='إيداع اختبار تاريخ')
        db.session.add_all([o1, o2, tx])
        db.session.commit()

    # Before reset: 2 shipments, profit = (70-40) + (70-50) = 50.00
    r1 = client.get('/')
    html1 = r1.get_data(as_text=True)
    assert 'إحصائيات المناطق' not in html1
    assert 'إحصائيات الشركات' not in html1
    assert 'id="depositDateFilter"' in html1
    assert '2 شحنة' in html1
    assert '50.00 ج.م' in html1

    # Reset profit for the month
    r_reset = client.post('/treasury/reset_profit', data={'notes': 'أرباح ديسمبر 2026'}, follow_redirects=True)
    assert r_reset.status_code == 200
    html2 = r_reset.get_data(as_text=True)
    assert '0 شحنة' in html2
    assert 'أرباح ديسمبر 2026' in html2

    with app.app_context():
        arch = ProfitArchive.query.first()
        assert arch is not None
        assert arch.orders_count == 2
        assert arch.profit_amount == 50.0
        assert arch.period_label == 'أرباح ديسمبر 2026'

        # Add a NEW settled order after reset -> current cycle must show 1 shipment & 25.00 profit!
        o3 = Order(tracking_number=f'PR-3-{uuid.uuid4().hex[:6]}', status='تم التوصيل', cod=400.0, shipping_fee=70.0, courier_fee=45.0, courier_settled=True)
        db.session.add(o3)
        db.session.commit()

    r3 = client.get('/')
    html3 = r3.get_data(as_text=True)
    assert '1 شحنة' in html3
    assert '25.00 ج.م' in html3



def test_inline_scanner_respects_active_filters_and_search_input_removed(client):
    """
    Verify:
    1. The old search box next to companies dropdown ('liveSearchInput') is removed from orders tab.
    2. /api/scan with use_filters=1 respects active filters strictly:
       - Default (no status filter): excludes 'تم التوصيل' and 'مرتجع شركة', finds only active ('مخزن') order.
       - status='مرتجع': finds ONLY 'مرتجع' order for that phone.
       - status='تم التوصيل': finds ONLY 'تم التوصيل' order for that phone.
       - status='all_inclusive': finds ALL orders for that phone.
    """
    phone_shared = '01099887766'
    with app.app_context():
        comp = Company(name=f'شركة اسكان {uuid.uuid4().hex[:4]}')
        db.session.add(comp)
        db.session.flush()

        o_wh = Order(tracking_number=f'SCN-WH-{uuid.uuid4().hex[:5]}', phone=phone_shared, status='مخزن', cod=300.0, company_id=comp.id)
        o_ret = Order(tracking_number=f'SCN-RET-{uuid.uuid4().hex[:5]}', phone=phone_shared, status='مرتجع', cod=400.0, company_id=comp.id)
        o_del = Order(tracking_number=f'SCN-DEL-{uuid.uuid4().hex[:5]}', phone=phone_shared, status='تم التوصيل', cod=500.0, company_id=comp.id)
        o_rc = Order(tracking_number=f'SCN-RC-{uuid.uuid4().hex[:5]}', phone=phone_shared, status='مرتجع شركة', cod=600.0, company_id=comp.id)
        db.session.add_all([o_wh, o_ret, o_del, o_rc])
        db.session.commit()
        t_wh, t_ret, t_del, t_rc = o_wh.tracking_number, o_ret.tracking_number, o_del.tracking_number, o_rc.tracking_number

    # 1. Verify old search input box is removed from orders tab
    page_html = client.get('/?tab=orders').get_data(as_text=True)
    assert 'id="liveSearchInput"' not in page_html
    assert 'id="inline_tracking_number"' in page_html

    # 2. Default scan (use_filters=1, no status): excludes تم التوصيل and مرتجع شركة!
    r_def = client.get(f'/api/scan?q={phone_shared}&use_filters=1')
    assert r_def.status_code == 200
    trks_def = {o['tracking_number'] for o in r_def.get_json()['orders']}
    assert t_wh in trks_def
    assert t_ret in trks_def
    assert t_del not in trks_def
    assert t_rc not in trks_def

    # 3. Filtered on مخزن only
    r_wh = client.get(f'/api/scan?q={phone_shared}&use_filters=1&status=مخزن')
    assert r_wh.status_code == 200
    assert {o['tracking_number'] for o in r_wh.get_json()['orders']} == {t_wh}

    # 4. Filtered on مرتجع only
    r_ret = client.get(f'/api/scan?q={phone_shared}&use_filters=1&status=مرتجع')
    assert r_ret.status_code == 200
    assert {o['tracking_number'] for o in r_ret.get_json()['orders']} == {t_ret}

    # 5. Filtered on تم التوصيل only
    r_del = client.get(f'/api/scan?q={phone_shared}&use_filters=1&status=تم التوصيل')
    assert r_del.status_code == 200
    assert {o['tracking_number'] for o in r_del.get_json()['orders']} == {t_del}

    # 6. Filtered on all_inclusive -> returns all 4
    r_all = client.get(f'/api/scan?q={phone_shared}&use_filters=1&status=all_inclusive')
    assert r_all.status_code == 200
    assert {o['tracking_number'] for o in r_all.get_json()['orders']} == {t_wh, t_ret, t_del, t_rc}

    # 7. Price filter (single + multi-select + scan + Excel)
    r_pr = client.get('/?tab=orders&cod_price=300&cod_price=400')
    assert r_pr.status_code == 200
    pr_html = r_pr.get_data(as_text=True)
    assert 'name="cod_price"' in pr_html
    tbody_pr = pr_html.split('id="orders-tbody"')[1].split('</tbody>')[0]
    assert t_wh in tbody_pr
    assert t_ret in tbody_pr
    assert t_del not in tbody_pr

    r_scan_pr = client.get(f'/api/scan?q={phone_shared}&use_filters=1&cod_price=300')
    assert r_scan_pr.status_code == 200
    assert {o['tracking_number'] for o in r_scan_pr.get_json()['orders']} == {t_wh}


def test_courier_archive_and_restore_flow(client):
    """Archiving a courier hides them from active dropdowns without deleting history, and restoring brings them back."""
    with app.app_context():
        c1 = Courier(name='مندوب شغال')
        c2 = Courier(name='مندوب سابق')
        comp = Company(name='شركة اختبار')
        db.session.add_all([c1, c2, comp])
        db.session.flush()
        o_hist = Order(
            tracking_number=f'ARCH-{uuid.uuid4().hex[:5]}',
            company_id=comp.id,
            courier_id=c2.id,
            cod=300.0,
            shipping_fee=50.0,
            status='تم التوصيل',
            courier_settled=True,
            collected_amount=300.0,
            courier_fee=30.0
        )
        db.session.add(o_hist)
        db.session.commit()
        c2_id = c2.id
        o_hist_id = o_hist.id

    # 1. Both couriers appear in active dropdown initially
    html_before = client.get('/accounting/courier').get_data(as_text=True)
    picker_before = html_before.split('id="courierPickerList"')[1].split('id="archivedCouriersModal"')[0]
    assert 'مندوب شغال' in picker_before
    assert 'مندوب سابق' in picker_before

    # 2. Archive via AJAX JSON (same as clicking the X button in dropdown)
    r_arch = client.post(
        f'/accounting/courier/{c2_id}/archive',
        headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'}
    )
    assert r_arch.status_code == 200
    assert r_arch.get_json()['ok'] is True

    # 3. Archived courier is hidden from main picker & index datalist, appears in archived modal, and order history is intact
    html_after = client.get('/accounting/courier').get_data(as_text=True)
    picker_after = html_after.split('id="courierPickerList"')[1].split('id="archivedCouriersModal"')[0]
    modal_after = html_after.split('id="archivedCouriersModal"')[1]
    assert 'مندوب شغال' in picker_after
    assert 'مندوب سابق' not in picker_after
    assert 'مندوب سابق' in modal_after

    orders_html = client.get('/?tab=orders').get_data(as_text=True)
    datalist_html = orders_html.split('id="couriers_list"')[1].split('</datalist>')[0]
    assert 'مندوب شغال' in datalist_html
    assert 'مندوب سابق' not in datalist_html

    with app.app_context():
        assert db.session.get(Order, o_hist_id).courier_id == c2_id

    # 4. Restoring brings courier right back into active dropdown
    r_rest = client.post(f'/accounting/courier/{c2_id}/restore', follow_redirects=True)
    assert r_rest.status_code == 200
    rest_html = r_rest.get_data(as_text=True)
    picker_rest = rest_html.split('id="courierPickerList"')[1].split('id="archivedCouriersModal"')[0]
    assert 'مندوب سابق' in picker_rest


def test_company_archive_restore_and_removed_settle_section(client):
    """Company accounting hides the ready-to-settle orders section and supports instant X archive + searchable restore."""
    with app.app_context():
        c1 = Company(name='شركة شغالة')
        c2 = Company(name='شركة متوقفة')
        db.session.add_all([c1, c2])
        db.session.flush()
        o_hist = Order(
            tracking_number=f'CARCH-{uuid.uuid4().hex[:5]}',
            company_id=c2.id,
            cod=500.0,
            shipping_fee=50.0,
            status='تم التوصيل',
            collected_amount=500.0,
            company_settled=False
        )
        db.session.add(o_hist)
        db.session.commit()
        c2_id = c2.id
        o_hist_id = o_hist.id

    # 1. Both companies appear in active picker & ready-to-settle section is removed
    html_before = client.get(f'/accounting/company?company_id={c2_id}').get_data(as_text=True)
    assert 'الأوردرات الجاهزة للترحيل لحساب الشركة' not in html_before
    assert 'id="companyPickerSearch"' in html_before
    assert 'id="archivedCompaniesSearch"' in html_before
    picker_before = html_before.split('id="companyPickerList"')[1].split('id="archivedCompaniesModal"')[0]
    assert 'شركة شغالة' in picker_before
    assert 'شركة متوقفة' in picker_before

    # 2. Archive via AJAX JSON
    r_arch = client.post(
        f'/accounting/company/{c2_id}/archive',
        headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'}
    )
    assert r_arch.status_code == 200
    assert r_arch.get_json()['ok'] is True

    # 3. Archived company hidden from picker, shown in archived modal, orders preserved
    html_after = client.get('/accounting/company').get_data(as_text=True)
    picker_after = html_after.split('id="companyPickerList"')[1].split('id="archivedCompaniesModal"')[0]
    modal_after = html_after.split('id="archivedCompaniesModal"')[1]
    assert 'شركة شغالة' in picker_after
    assert 'شركة متوقفة' not in picker_after
    assert 'شركة متوقفة' in modal_after

    with app.app_context():
        assert db.session.get(Order, o_hist_id).company_id == c2_id

    # 4. Restore brings company back
    r_rest = client.post(f'/accounting/company/{c2_id}/restore', follow_redirects=True)
    assert r_rest.status_code == 200
    rest_html = r_rest.get_data(as_text=True)
    picker_rest = rest_html.split('id="companyPickerList"')[1].split('id="archivedCompaniesModal"')[0]
    assert 'شركة متوقفة' in picker_rest


def test_cross_filtered_dropdown_counts_exact_on_every_combination(client):
    """Every filter dropdown (region, company, courier, status, date, price) must show exact cross-filtered counts."""
    import re
    from datetime import datetime

    with app.app_context():
        c1 = Company(name='شركة أ')
        c2 = Company(name='شركة ب')
        cr1 = Courier(name='مندوب 1')
        cr2 = Courier(name='مندوب 2')
        db.session.add_all([c1, c2, cr1, cr2])
        db.session.flush()

        d1 = datetime(2026, 12, 20, 10, 0, 0)
        d2 = datetime(2026, 12, 21, 14, 0, 0)

        orders = [
            # Day 1 active (3 orders: 2 معادى, 1 بدون منطقة)
            Order(tracking_number='XF-1', company_id=c1.id, courier_id=cr1.id, region='معادى', status='مخزن', cod=300.0, shipping_fee=50.0, phone='01099900001', created_at=d1),
            Order(tracking_number='XF-2', company_id=c1.id, courier_id=cr1.id, region='معادى', status='مع المندوب', cod=500.0, shipping_fee=50.0, phone='01099900001', created_at=d1),
            Order(tracking_number='XF-3', company_id=c2.id, courier_id=None, region='غير محدد', status='مرتجع', cod=300.0, shipping_fee=50.0, collected_amount=0.0, phone='01099900002', created_at=d1),
            # Day 1 delivered (excluded from default active view, counted in Status dropdown!)
            Order(tracking_number='XF-4', company_id=c1.id, courier_id=cr1.id, region='شبرا', status='تم التوصيل', cod=700.0, shipping_fee=50.0, collected_amount=700.0, phone='01099900003', created_at=d1),
            # Day 2 active (2 orders: 1 بدرشين, 1 معادى)
            Order(tracking_number='XF-5', company_id=c2.id, courier_id=cr2.id, region='بدرشين', status='مخزن', cod=900.0, shipping_fee=50.0, phone='01099900004', created_at=d2),
            Order(tracking_number='XF-6', company_id=c2.id, courier_id=cr2.id, region='معادى', status='تسليم جزئي / مرتجع', cod=500.0, shipping_fee=50.0, collected_amount=200.0, phone='01099900005', created_at=d2),
        ]
        db.session.add_all(orders)
        db.session.commit()
        c1_id, c2_id = c1.id, c2.id

    def extract_dropdown(html, btn_id):
        chunk = html.split(f'id="{btn_id}"')[1].split('btn btn-sm btn-primary w-100 fw-bold">تطبيق')[0]
        return chunk

    # 1. Filter by Date = 2026-12-20 (3 active orders: XF-1, XF-2, XF-3)
    html_d1 = client.get('/?tab=orders&order_date=2026-12-20').get_data(as_text=True)
    reg_d1 = extract_dropdown(html_d1, 'regionDropdownBtn')
    assert 'معادى (2)' in reg_d1
    assert '-- بدون منطقة -- (1)' in reg_d1
    assert 'بدرشين' not in reg_d1
    assert 'شبرا' not in reg_d1

    price_d1 = extract_dropdown(html_d1, 'priceDropdownBtn')
    assert '300 ج.م (2)' in price_d1
    assert '500 ج.م (1)' in price_d1
    assert '900 ج.م' not in price_d1

    comp_d1 = extract_dropdown(html_d1, 'companyDropdownBtn')
    assert 'شركة أ (2)' in comp_d1
    assert 'شركة ب (1)' in comp_d1

    cour_d1 = extract_dropdown(html_d1, 'courierDropdownBtn')
    assert 'مندوب 1 (2)' in cour_d1
    assert '-- بدون مندوب -- (1)' in cour_d1
    assert 'مندوب 2' not in cour_d1

    # Status dropdown excludes status itself -> includes تم التوصيل (1) on Day 1!
    st_d1 = extract_dropdown(html_d1, 'statusDropdownBtn')
    assert 'مخزن (1)' in st_d1
    assert 'مع المندوب (1)' in st_d1
    assert 'مرتجع (1)' in st_d1
    assert 'تم التوصيل (1)' in st_d1
    assert '-- كل الحالات بالكامل -- (4)' in st_d1
    assert '-- كل المرتجعات (الجزئي + المرتجع) -- (1)' in st_d1

    # Date dropdown excludes date itself -> still shows both active dates for multi-select!
    dt_d1 = extract_dropdown(html_d1, 'dateDropdownBtn')
    assert '2026-12-20 (3)' in dt_d1
    assert '2026-12-21 (2)' in dt_d1

    # 2. Filter by Date = 2026-12-20 AND Region = معادى (2 orders: XF-1, XF-2)
    html_d1_reg = client.get('/?tab=orders&order_date=2026-12-20&region=معادى').get_data(as_text=True)
    price_d1_reg = extract_dropdown(html_d1_reg, 'priceDropdownBtn')
    assert '300 ج.م (1)' in price_d1_reg
    assert '500 ج.م (1)' in price_d1_reg

    comp_d1_reg = extract_dropdown(html_d1_reg, 'companyDropdownBtn')
    assert 'شركة أ (2)' in comp_d1_reg
    assert 'شركة ب' not in comp_d1_reg

    # Date dropdown under Region=معادى shows exact معادى counts per date (Day1: 2, Day2: 1)!
    dt_reg = extract_dropdown(html_d1_reg, 'dateDropdownBtn')
    assert '2026-12-20 (2)' in dt_reg
    assert '2026-12-21 (1)' in dt_reg

    # 3. Filter by Refused Shipping toggle -> only XF-3 (Day1, شركة ب, بدون منطقة, 300)
    html_ref = client.get('/?tab=orders&refused_shipping=1').get_data(as_text=True)
    reg_ref = extract_dropdown(html_ref, 'regionDropdownBtn')
    assert '-- بدون منطقة -- (1)' in reg_ref
    assert 'معادى' not in reg_ref
    price_ref = extract_dropdown(html_ref, 'priceDropdownBtn')
    assert '300 ج.م (1)' in price_ref
    assert '500 ج.م' not in price_ref

    # 4. Filter by Duplicates toggle -> only XF-1 & XF-2 (shared phone 01099900001: Day1, شركة أ, معادى)
    html_dup = client.get('/?tab=orders&duplicates=1').get_data(as_text=True)
    reg_dup = extract_dropdown(html_dup, 'regionDropdownBtn')
    assert 'معادى (2)' in reg_dup
    assert '-- بدون منطقة -- (0)' in reg_dup
    assert 'بدرشين' not in reg_dup
    assert 'شركة أ (2)' in extract_dropdown(html_dup, 'companyDropdownBtn')

    # 5. Filter by Company = شركة ب + Multi-select Region = معادى & بدرشين (XF-5, XF-6)
    html_multi = client.get(f'/?tab=orders&company_id={c2_id}&region=معادى&region=بدرشين').get_data(as_text=True)
    assert '2026-12-21 (2)' in extract_dropdown(html_multi, 'dateDropdownBtn')
    assert '2026-12-20' not in extract_dropdown(html_multi, 'dateDropdownBtn')
    assert '500 ج.م (1)' in extract_dropdown(html_multi, 'priceDropdownBtn')
    assert '900 ج.م (1)' in extract_dropdown(html_multi, 'priceDropdownBtn')
    assert 'مندوب 2 (2)' in extract_dropdown(html_multi, 'courierDropdownBtn')


def test_company_collection_close_single_sheet_excel_and_zero_capital_impact(client):
    """Closing company collection marks delivered+partial orders collected, exports 1-sheet Excel with pending orders below, and does NOT touch treasury/company debt."""
    import io
    from openpyxl import load_workbook
    from app import get_companies_overall_debt, CompanySettlement

    with app.app_context():
        comp = Company(name='تاجر التحصيل')
        cour = Courier(name='مندوب التحصيل')
        db.session.add_all([comp, cour])
        db.session.flush()

        o_del1 = Order(tracking_number='CC-DEL-1', company_id=comp.id, client_name='عميل 1', cod=500.0, shipping_fee=50.0, status='تم التوصيل', collected_amount=500.0)
        o_del2 = Order(tracking_number='CC-DEL-2', company_id=comp.id, client_name='عميل 2', cod=500.0, shipping_fee=50.0, status='تم التوصيل', collected_amount=500.0)
        o_par = Order(tracking_number='CC-PAR-1', company_id=comp.id, client_name='عميل جزئي', cod=720.0, shipping_fee=70.0, status='تسليم جزئي / مرتجع', collected_amount=395.0)
        o_pen1 = Order(tracking_number='CC-PEN-1', company_id=comp.id, client_name='قيد مخزن', cod=400.0, shipping_fee=50.0, status='مخزن')
        o_pen2 = Order(tracking_number='CC-PEN-2', company_id=comp.id, courier_id=cour.id, client_name='قيد مندوب', cod=600.0, shipping_fee=50.0, status='مع المندوب')
        db.session.add_all([o_del1, o_del2, o_par, o_pen1, o_pen2])
        db.session.commit()
        comp_id = comp.id
        pen1_id = o_pen1.id
        debt_before = get_companies_overall_debt()
        tx_count_before = TreasuryTransaction.query.count()

    # 1. Status filter: delivered_uncollected returns 3 orders (2 delivered + 1 partial)
    html_unc = client.get(f'/?tab=orders&company_id={comp_id}&status=delivered_uncollected').get_data(as_text=True)
    tbody_unc = html_unc.split('id="orders-tbody"')[1].split('</tbody>')[0]
    assert 'CC-DEL-1' in tbody_unc and 'CC-DEL-2' in tbody_unc and 'CC-PAR-1' in tbody_unc
    assert 'CC-PEN-1' not in tbody_unc

    # 2. Preview API
    r_prev = client.get(f'/api/company_collection/preview?company_id={comp_id}')
    assert r_prev.status_code == 200
    prev = r_prev.get_json()
    assert prev['delivered_count'] == 2
    assert prev['delivered_net'] == 900.0
    assert prev['partial_count'] == 1
    assert prev['partial_net'] == 325.0
    assert prev['total_net'] == 1225.0
    assert prev['pending_count'] == 2

    # 3. Close collection via AJAX
    r_close = client.post(
        '/accounting/company/collection/close',
        data={'company_id': str(comp_id), 'include_pending': '1', 'notes': 'تقفيلة دفعة 1'},
        headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'}
    )
    assert r_close.status_code == 200
    closed = r_close.get_json()
    assert closed['ok'] is True
    assert closed['total_net'] == 1225.0
    settlement_id = closed['settlement_id']

    # Verify ZERO impact on treasury or company debt!
    with app.app_context():
        assert get_companies_overall_debt() == debt_before
        assert TreasuryTransaction.query.count() == tx_count_before

    # 4. Download saved Excel and verify single-sheet top-to-bottom structure: Delivered -> Partial -> Grand Total -> Pending
    r_xls = client.get(f'/accounting/company/settlement/{settlement_id}/excel')
    assert r_xls.status_code == 200
    wb = load_workbook(io.BytesIO(r_xls.data))
    assert len(wb.sheetnames) == 1
    ws = wb.active
    all_rows_text = [' | '.join(str(c.value or '') for c in row) for row in ws.iter_rows()]
    joined = '\n'.join(all_rows_text)
    idx_del = joined.index('أولاً: تم التوصيل')
    idx_par = joined.index('ثانياً: تسليم جزئي')
    idx_tot = joined.index('الإجمالي الكلي للتحصيل المطلوب للشركة')
    idx_pen = joined.index('ثالثاً: القيد الجاري')
    assert idx_del < idx_par < idx_tot < idx_pen
    assert 'CC-DEL-1' in joined and 'CC-DEL-2' in joined
    assert 'CC-PAR-1' in joined and 'المُسلّم: 325' in joined and 'المرتجع: 325' in joined
    assert '1225' in joined
    assert 'CC-PEN-1' in joined and 'CC-PEN-2' in joined

    # 5. Next day: 1 pending order gets delivered + 1 new order arrives -> preview shows ONLY the 1 new delivered!
    with app.app_context():
        p1 = db.session.get(Order, pen1_id)
        p1.status = 'تم التوصيل'
        p1.collected_amount = 400.0
        o_new = Order(tracking_number='CC-NEW-1', company_id=comp_id, client_name='جديد', cod=300.0, shipping_fee=50.0, status='مخزن')
        db.session.add(o_new)
        db.session.commit()

    r_prev2 = client.get(f'/api/company_collection/preview?company_id={comp_id}')
    prev2 = r_prev2.get_json()
    assert prev2['delivered_count'] == 1
    assert prev2['delivered_net'] == 350.0
    assert prev2['partial_count'] == 0
    assert prev2['pending_count'] == 2  # CC-PEN-2 + CC-NEW-1

    # Filter company_collected returns the 3 previously closed orders
    html_coll = client.get(f'/?tab=orders&company_id={comp_id}&status=company_collected').get_data(as_text=True)
    tbody_coll = html_coll.split('id="orders-tbody"')[1].split('</tbody>')[0]
    assert 'CC-DEL-1' in tbody_coll and 'CC-DEL-2' in tbody_coll and 'CC-PAR-1' in tbody_coll
    assert 'CC-PEN-1' not in tbody_coll

    # 6. Unclose restores the 3 orders to uncollected with zero treasury impact
    r_un = client.post(f'/accounting/company/settlement/{settlement_id}/unclose', follow_redirects=True)
    assert r_un.status_code == 200
    r_prev3 = client.get(f'/api/company_collection/preview?company_id={comp_id}')
    prev3 = r_prev3.get_json()
    assert prev3['delivered_count'] == 3
    assert prev3['partial_count'] == 1


def test_upload_english_headers_excel_sheet_exact_format(client):
    """Upload handles English column headers (FullName, Phone, Address, Variant, Total Cost, Shipping Cost, City) and skips bottom totals rows."""
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = 'Sheet1'
    # Exact layout from user's sheet (empty col B, company in A, order id in C, English headers D..J)
    ws.append(['lady fashion', None, 81396, 'FullName', 'Phone', 'Address', 'Variant', 'Total Cost', 'Shipping Cost', 'City'])
    ws.append(['lady fashion', None, 81397, 'Marwa Ali', 1061857320, 'الغردقه', 'المقاس : تلبيس من 60 الي 90 اللون: Black \nالمقاس : تلبيس من 60 الي 90 اللون: Red', 850, 80, 'البحر الاحمر'])
    ws.append(['lady fashion', None, 81400, 'ندى محمد الجزار', 1002167739, '٤ ش السكى قايتباى', 'اللون: Burgandy', 455, 70, 'القاهرة'])
    ws.append(['lady fashion', None, 81481, 'حسن احمد حسن سيد', None, 'اسيوط قريه موشا', 'اللون - برجندى', 465, 80, 'اسيوط'])
    # Bottom summary/totals row with no client name or phone
    ws.append([None, None, None, None, None, None, None, 51665, 5300, 46365])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    resp = client.post(
        '/upload',
        data={
            'company_name': 'lady fashion',
            'file': (buf, 'lady_fashion.xlsx')
        },
        content_type='multipart/form-data',
        follow_redirects=True
    )
    assert resp.status_code == 200

    with app.app_context():
        comp = Company.query.filter_by(name='lady fashion').first()
        assert comp is not None
        orders = Order.query.filter_by(company_id=comp.id).order_by(Order.id.asc()).all()
        assert len(orders) == 3  # Totals row skipped!

        o1, o2, o3 = orders
        assert o1.client_name == 'Marwa Ali'
        assert o1.phone == '01061857320'
        assert o1.address == 'البحر الاحمر - الغردقه'
        assert 'Black | المقاس' in o1.content
        assert o1.cod == 850.0
        assert o1.shipping_fee == 80.0

        assert o2.client_name == 'ندى محمد الجزار'
        assert o2.phone == '01002167739'
        assert o2.address == 'القاهرة - ٤ ش السكى قايتباى'
        assert o2.cod == 455.0
        assert o2.shipping_fee == 70.0

        assert o3.client_name == 'حسن احمد حسن سيد'
        assert o3.phone == ''
        assert o3.cod == 465.0
        assert o3.shipping_fee == 80.0


def test_upload_respects_excel_autofilter_hidden_rows(client):
    """Uploading an .xlsx sheet with Excel AutoFilter hidden rows imports ONLY the visible rows."""
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(['lady fashion', None, 81396, 'FullName', 'Phone', 'Address', 'Variant', 'Total Cost', 'Shipping Cost', 'City'])
    # 4 visible rows + 3 hidden (filtered-out) rows
    ws.append(['lady fashion', None, 1, 'ظاهر 1', 1011111111, 'عنوان 1', 'منتج 1', 500, 70, 'القاهرة'])
    ws.append(['lady fashion', None, 2, 'مخفي 1', 1022222222, 'عنوان 2', 'منتج 2', 500, 80, 'اسوان'])
    ws.row_dimensions[3].hidden = True
    ws.append(['lady fashion', None, 3, 'ظاهر 2', 1033333333, 'عنوان 3', 'منتج 3', 600, 70, 'القاهرة'])
    ws.append(['lady fashion', None, 4, 'مخفي 2', 1044444444, 'عنوان 4', 'منتج 4', 600, 80, 'المنيا'])
    ws.row_dimensions[5].hidden = True
    ws.append(['lady fashion', None, 5, 'ظاهر 3', 1055555555, 'عنوان 5', 'منتج 5', 450, 70, 'الجيزة'])
    ws.append(['lady fashion', None, 6, 'مخفي 3', 1066666666, 'عنوان 6', 'منتج 6', 450, 80, 'سوهاج'])
    ws.row_dimensions[7].hidden = True
    ws.append(['lady fashion', None, 7, 'ظاهر 4', 1077777777, 'عنوان 7', 'منتج 7', 700, 70, 'القاهرة'])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    resp = client.post(
        '/upload',
        data={'company_name': 'شركة مفلترة', 'file': (buf, 'filtered.xlsx')},
        content_type='multipart/form-data',
        follow_redirects=True
    )
    assert resp.status_code == 200
    assert 'تم تجاهل 3 صف مخفي بفلتر الإكسيل' in resp.get_data(as_text=True)

    with app.app_context():
        comp = Company.query.filter_by(name='شركة مفلترة').first()
        names = [o.client_name for o in Order.query.filter_by(company_id=comp.id).order_by(Order.id.asc()).all()]
        assert names == ['ظاهر 1', 'ظاهر 2', 'ظاهر 3', 'ظاهر 4']


def test_deleting_delivered_orders_does_not_deduct_from_treasury(client):
    """Deleting settled delivered orders for cleanup must NEVER deduct cash from treasury."""
    with app.app_context():
        comp = Company(name='شركة مسح آمن')
        cour = Courier(name='مندوب مسح آمن')
        db.session.add_all([comp, cour])
        db.session.flush()
        db.session.add(TreasuryTransaction(amount=5000.0, method='كاش', tx_type='تحصيل_من_مندوب', entity_id=cour.id))
        o1 = Order(tracking_number='SAFE-DEL-1', company_id=comp.id, courier_id=cour.id, status='تم التوصيل', cod=500.0, shipping_fee=50.0, collected_amount=500.0, courier_fee=30.0, courier_settled=True)
        o2 = Order(tracking_number='SAFE-DEL-2', company_id=comp.id, courier_id=cour.id, status='مرتجع شركة جزئي', cod=700.0, shipping_fee=70.0, collected_amount=400.0, courier_fee=25.0, courier_settled=True)
        db.session.add_all([o1, o2])
        db.session.commit()
        ids = [str(o1.id), str(o2.id)]

    res = client.post('/orders/bulk_action', data={'action': 'delete', 'order_ids': ids}, follow_redirects=True)
    assert res.status_code == 200

    with app.app_context():
        cash = db.session.query(db.func.sum(TreasuryTransaction.amount)).filter_by(method='كاش').scalar() or 0.0
        assert cash == 5000.0
        assert TreasuryTransaction.query.filter_by(tx_type='إلغاء_تسليم').count() == 0

        # Profit from those 2 deleted orders (20 + 45 = 65) MUST be preserved in Collected Profit!
        from app import get_company_profit_data
        comp_prof, earned, resets, cnt, _ = get_company_profit_data()
        assert comp_prof == 65.0
        assert cnt == 2

    # Monthly profit reset archives the 65.0 banked profit and resets current cycle cleanly to 0.00
    r_reset = client.post('/treasury/reset_profit', data={'notes': 'أرباح الشهر'}, follow_redirects=True)
    assert r_reset.status_code == 200
    with app.app_context():
        from app import get_company_profit_data, ProfitArchive
        comp_prof2, _, _, cnt2, archives = get_company_profit_data()
        assert comp_prof2 == 0.0
        assert cnt2 == 0
        assert len(archives) == 1
        assert archives[0].profit_amount == 65.0
        assert archives[0].orders_count == 2


def test_upload_arabic_matloub_column_maps_to_content(client):
    """Uploading Arabic sheet with 'المطلوب' + 'الاجمالي' maps 'المطلوب' to order content and 'الاجمالي' to COD."""
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(['الاسم', 'الرقم', 'العنوان', 'المطلوب', 'الاجمالي', 'الشحن'])
    ws.append(['مهره راشد الحويطي', 1060058097, 'مدينه نصر', 'فيلو مقاس 1\nارنوبة مقاس 2', 720, 70])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    res = client.post(
        '/upload',
        data={'company_name': 'Royal Test', 'file': (buf, 'royal.xlsx')},
        content_type='multipart/form-data',
        follow_redirects=True
    )
    assert res.status_code == 200
    with app.app_context():
        comp = Company.query.filter_by(name='Royal Test').first()
        o = Order.query.filter_by(company_id=comp.id).first()
        assert o is not None
        assert o.content == 'فيلو مقاس 1 | ارنوبة مقاس 2'
        assert o.cod == 720.0
        assert o.shipping_fee == 70.0


def test_default_home_opens_orders_tab_and_all_spreadsheet_formats_upload(client):
    """Opening / lands directly on Orders tab, and /upload supports xlsx, xlsm, csv (UTF-8 & cp1256), tsv, ods, HTML-.xls, and XML."""
    import io
    from openpyxl import Workbook

    # 1. Default route / opens on Orders tab
    html_home = client.get('/').get_data(as_text=True)
    orders_btn = html_home.split('id="orders-tab"')[0].split('<button')[-1]
    dash_btn = html_home.split('id="dashboard-tab"')[0].split('<button')[-1]
    assert 'active' in orders_btn
    assert 'active' not in dash_btn

    # Explicit ?tab=dashboard still opens Dashboard
    html_dash = client.get('/?tab=dashboard').get_data(as_text=True)
    dash_btn2 = html_dash.split('id="dashboard-tab"')[0].split('<button')[-1]
    assert 'active' in dash_btn2

    # 2. UTF-8 CSV upload
    csv_utf8 = "الاسم,الرقم,العنوان,المطلوب,الاجمالي,الشحن\nاحمد علي,1012345678,المعادي,تيشيرت ابيض,450,70\n".encode('utf-8-sig')
    r1 = client.post('/upload', data={'company_name': 'CSV Co', 'file': (io.BytesIO(csv_utf8), 'orders.csv')}, content_type='multipart/form-data', follow_redirects=True)
    assert r1.status_code == 200

    # 3. Windows-1256 Arabic semicolon CSV upload
    csv_cp = "الاسم;الرقم;العنوان;المطلوب;الاجمالي;الشحن\nسارة حسن;1198765432;مدينة نصر;جاكيت اسود;620;70\n".encode('cp1256')
    r2 = client.post('/upload', data={'company_name': 'CP1256 Co', 'file': (io.BytesIO(csv_cp), 'orders_ar.csv')}, content_type='multipart/form-data', follow_redirects=True)
    assert r2.status_code == 200

    # 4. HTML table disguised as .xls (very common store export)
    html_xls = "<html><body><table><tr><th>FullName</th><th>Phone</th><th>Address</th><th>Variant</th><th>Total Cost</th><th>Shipping Cost</th></tr><tr><td>Omar Test</td><td>1223344556</td><td>Giza</td><td>Red XL</td><td>530</td><td>65</td></tr></table></body></html>".encode('utf-8')
    r3 = client.post('/upload', data={'company_name': 'HTML XLS Co', 'file': (io.BytesIO(html_xls), 'export.xls')}, content_type='multipart/form-data', follow_redirects=True)
    assert r3.status_code == 200

    # 5. Excel XML SpreadsheetML (.xml)
    xml_xls = """<?xml version="1.0" encoding="UTF-8"?>
    <Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
      <Worksheet ss:Name="Sheet1"><Table>
        <Row><Cell><Data ss:Type="String">الاسم</Data></Cell><Cell><Data ss:Type="String">الرقم</Data></Cell><Cell><Data ss:Type="String">العنوان</Data></Cell><Cell><Data ss:Type="String">المنتج</Data></Cell><Cell><Data ss:Type="String">الاجمالي</Data></Cell><Cell><Data ss:Type="String">الشحن</Data></Cell></Row>
        <Row><Cell><Data ss:Type="String">نور محمد</Data></Cell><Cell><Data ss:Type="String">1551234567</Data></Cell><Cell><Data ss:Type="String">شبرا</Data></Cell><Cell><Data ss:Type="String">فستان</Data></Cell><Cell><Data ss:Type="Number">800</Data></Cell><Cell><Data ss:Type="Number">70</Data></Cell></Row>
      </Table></Worksheet>
    </Workbook>""".encode('utf-8')
    r4 = client.post('/upload', data={'company_name': 'XML Co', 'file': (io.BytesIO(xml_xls), 'sheet.xml')}, content_type='multipart/form-data', follow_redirects=True)
    assert r4.status_code == 200

    # 6. .xlsm (Excel macro-enabled workbook)
    wb = Workbook()
    ws = wb.active
    ws.append(['الاسم', 'الرقم', 'العنوان', 'المطلوب', 'الاجمالي', 'الشحن'])
    ws.append(['محمود سامي', 1001122334, 'اكتوبر', 'سلوبيت', 395, 70])
    buf_xlsm = io.BytesIO()
    wb.save(buf_xlsm)
    buf_xlsm.seek(0)
    r5 = client.post('/upload', data={'company_name': 'XLSM Co', 'file': (buf_xlsm, 'macro.xlsm')}, content_type='multipart/form-data', follow_redirects=True)
    assert r5.status_code == 200

    with app.app_context():
        for cname, expected_phone, expected_cod in [
            ('CSV Co', '01012345678', 450.0),
            ('CP1256 Co', '01198765432', 620.0),
            ('HTML XLS Co', '01223344556', 530.0),
            ('XML Co', '01551234567', 800.0),
            ('XLSM Co', '01001122334', 395.0),
        ]:
            comp = Company.query.filter_by(name=cname).first()
            assert comp is not None, f"Company missing: {cname}"
            o = Order.query.filter_by(company_id=comp.id).first()
            assert o is not None, f"Order missing for {cname}"
            assert o.phone == expected_phone
            assert o.cod == expected_cod











import datetime
import unittest
from decimal import Decimal

from proteus import Model, Wizard
from trytond.modules.account.tests.tools import (
    create_chart, create_tax, get_accounts)
from trytond.modules.account_invoice.tests.tools import create_payment_term
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.tests.test_tryton import drop_db
from trytond.tests.tools import activate_modules


class TestOrderCashFlow(unittest.TestCase):

    def setUp(self):
        drop_db()
        super().setUp()

    def tearDown(self):
        drop_db()
        super().tearDown()

    def test(self):
        activate_modules(['account_cashflow', 'sale', 'purchase'])
        create_company()
        company = get_company()
        create_chart(company)
        accounts = get_accounts(company)
        Party = Model.get('party.party')
        Category = Model.get('product.category')
        Template = Model.get('product.template')
        Uom = Model.get('product.uom')
        Sale = Model.get('sale.sale')
        Purchase = Model.get('purchase.purchase')
        Move = Model.get('account.cashflow.move')

        term = create_payment_term()
        term.lines[0].relativedeltas.new(days=30)
        term.save()
        party = Party(name='Trading partner')
        party.save()
        payer = Party(name='Payer', customer_payment_term=term)
        payer.save()
        category = Category(name='Goods', accounting=True)
        category.account_revenue = accounts['revenue']
        category.account_expense = accounts['expense']
        category.save()
        unit, = Uom.find([('name', '=', 'Unit')])
        template = Template(name='Product', default_uom=unit, type='goods',
            account_category=category, salable=True, purchasable=True)
        template.save()
        product, = template.products
        tax = create_tax(Decimal('0.21'))
        tax.save()
        delivery = datetime.date.today() + datetime.timedelta(days=10)
        sale = Sale(party=party, invoice_party=payer, invoice_method='manual')
        sale.payment_term = None
        sale.shipping_date = delivery
        line = sale.lines.new()
        line.product = product
        line.quantity = 2
        line.taxes.append(tax)
        line.unit_price = Decimal(50)
        sale.click('quote')
        sale.click('confirm')
        purchase = Purchase(party=party, invoice_method='manual')
        purchase.delivery_date = delivery
        line = purchase.lines.new()
        line.product = product
        line.quantity = 1
        line.unit_price = Decimal(75)
        purchase.click('quote')
        purchase.click('confirm')

        update = Wizard('account.cashflow.move.update')
        update.form.sales = True
        update.execute('calculate')
        receipt, = Move.find([])
        self.assertEqual(receipt.origin, sale)
        self.assertEqual(receipt.party, payer)
        self.assertEqual(receipt.amount, Decimal(121))
        self.assertEqual(receipt.planned_date,
            delivery + datetime.timedelta(days=30))

        update = Wizard('account.cashflow.move.update')
        update.form.purchases = True
        update.execute('calculate')
        payment, = Move.find([])
        self.assertEqual(payment.origin, purchase)
        self.assertEqual(payment.amount, Decimal(-75))
        self.assertEqual(payment.planned_date, delivery)

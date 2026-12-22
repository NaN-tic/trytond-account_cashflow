# =========================
# Account Cashflow Scenario
# =========================

# Imports
from trytond.modules.account_invoice.tests.tools import set_fiscalyear_invoice_sequences
from trytond.modules.account.tests.tools import create_fiscalyear, create_chart, get_accounts
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.tests.tools import activate_modules
from proteus import Model, Wizard
from decimal import Decimal
from dateutil.relativedelta import relativedelta
import datetime
import unittest
from trytond.tests.test_tryton import drop_db

class Test(unittest.TestCase):
    def setUp(self):
        drop_db()
        super().setUp()

    def tearDown(self):
        drop_db()
        super().tearDown()

    def test(self):

        today = datetime.date.today()
        yesterday = today - relativedelta(days=1)
        tomorrow = today + relativedelta(days=1)

        # Install account_cashflow
        config = activate_modules('account_cashflow')

        # Create company
        _ = create_company()
        company = get_company()

        # Create fiscal year
        fiscalyear = set_fiscalyear_invoice_sequences(
            create_fiscalyear(company))
        fiscalyear.click('create_period')
        period = fiscalyear.periods[0]

        # Create chart of accounts
        _ = create_chart(company)
        accounts = get_accounts(company)
        receivable = accounts['receivable']
        revenue = accounts['revenue']
        cash = accounts['cash']

        # Create parties
        Party = Model.get('party.party')
        customer = Party(name='Customer')
        customer.save()

        # Create Bank Account
        Bank = Model.get('bank')
        BankAccount = Model.get('bank.account')
        bparty = Party()
        bparty.name = 'Bank'
        bparty.save()
        bank = Bank(party=bparty)
        bank.save()
        bank_account = BankAccount()
        bank_account.bank = bank
        bank_number = bank_account.numbers.new()
        bank_number.type = 'iban'
        bank_number.number = 'BE82068896274468'
        bank_number = bank_account.numbers.new()
        bank_number.type = 'other'
        bank_number.number = 'not IBAN'
        bank_account.account = cash
        bank_account.save()

        # Create Moves to reconcile
        Journal = Model.get('account.journal')
        Move = Model.get('account.move')
        Line = Model.get('account.move.line')
        journal_revenue, = Journal.find([
                ('code', '=', 'REV'),
                ])
        journal_cash, = Journal.find([
                ('code', '=', 'CASH'),
                ])
        move = Move()
        move.period = period
        move.journal = journal_revenue
        move.date = period.start_date
        line = move.lines.new()
        line.account = revenue
        line.credit = Decimal(42)
        line = move.lines.new()
        line.account = receivable
        line.debit = Decimal(42)
        line.party = customer
        line.maturity_date = yesterday
        move.click('post')
        move = Move()
        move.period = period
        move.journal = journal_cash
        move.date = period.start_date
        line = move.lines.new()
        line.account = cash
        line.debit = Decimal(42)
        line = move.lines.new()
        line.account = receivable
        line.credit = Decimal(42)
        line.party = customer
        move.click('post')

        # Run Cashflow wizard
        cashflow = Wizard('account.cashflow.move.update')
        cashflow.execute('calculate')
        CashFlowMove = Model.get('account.cashflow.move')
        cflows = CashFlowMove.find([])
        self.assertEqual(len(cflows), 2)

        # Cash Flow Forecast
        CashFlowLineForecast = Model.get('account.cashflow.line.forecast')
        cforecasts = CashFlowLineForecast.find([])
        opening, overdue = cforecasts
        self.assertTrue(opening.opening)
        self.assertFalse(opening.overdue)
        self.assertTrue(overdue.overdue)
        self.assertEqual(overdue.balance, Decimal(84))

        manual = CashFlowMove(planned_date=tomorrow, amount=Decimal(-10),
            account=receivable, party=customer)
        manual.save()
        with config.set_context(cumulate_by_party=True):
            Forecast = Model.get('account.cashflow.line.forecast')
            lines = Forecast.find([('party', '=', customer.id)])
            self.assertEqual([l.balance for l in lines], [42, 32])

        cashflow = Wizard('account.cashflow.move.update')
        cashflow.form.include_overdue = False
        cashflow.execute('calculate')
        self.assertEqual(len(CashFlowMove.find([])), 2)
        cashflow = Wizard('account.cashflow.move.update')
        cashflow.form.date = yesterday
        cashflow.form.include_overdue = False
        cashflow.execute('calculate')
        self.assertEqual(len(CashFlowMove.find([])), 3)

        cashflow = Wizard('account.cashflow.move.update')
        cashflow.form.invoices = False
        cashflow.execute('calculate')
        self.assertEqual(len(CashFlowMove.find([])), 2)
        Wizard('account.move.reconcile_lines',
            Line.find([('account', '=', receivable.id)]))
        cashflow = Wizard('account.cashflow.move.update')
        cashflow.form.date = yesterday
        cashflow.execute('calculate')
        self.assertEqual(len(CashFlowMove.find([])), 2)
        self.assertEqual(CashFlowLineForecast.find([])[-1].balance, 32)
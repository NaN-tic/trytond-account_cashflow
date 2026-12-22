# -*- coding: utf-8 -*-
# This file is part of Tryton.  The COPYRIGHT file at the top level of this
# repository contains the full copyright notices and license terms.
from collections import defaultdict
from decimal import Decimal
from sql.aggregate import Sum
from sql import Null, Window
from trytond.model import ModelSQL, ModelView, fields
from trytond.pyson import If, Eval, PYSONEncoder
from trytond.wizard import (Wizard, StateView, StateAction, StateTransition,
    Button)
from trytond.pool import Pool
from trytond.transaction import Transaction


__all__ = ['CashFlowMove', 'CashFlowUpdateCalculate', 'CashFlowUpdate',
    'CashFlowLineForecastContext', 'CashFlowLineForecast']


class CashFlowMove(ModelSQL, ModelView):
    'Cash Flow Move'
    __name__ = 'account.cashflow.move'
    issue_date = fields.Date('Date', required=True)
    planned_date = fields.Date('Planned Date', required=True)
    description = fields.Char('Description')
    bank_account = fields.Many2One('account.account', 'Bank Account')
    amount = fields.Numeric('Amount', required=True, digits=(16, 2))
    party_required = fields.Function(fields.Boolean('Party Required'),
        'get_party_required')
    party = fields.Many2One('party.party', 'Party',
        states={
            'invisible': ~Eval('party_required', False),
        },
        context={
            'company': Eval('company', -1),
            },
        depends=['company'])
    account = fields.Many2One('account.account', 'Account', domain=[
            ('company', '=', Eval('company', -1)),
            ])
    origin = fields.Reference('Origin', selection='get_origin', readonly=True)
    system_computed = fields.Boolean('System Computed', readonly=True,
        help='Record computed by system')
    company = fields.Many2One('company.company', 'Company', required=True)
    planned_date_less_today = fields.Function(
        fields.Boolean('Planned Date Less Today'), 'get_planned_date_less_today')

    @classmethod
    def __setup__(cls):
        super(CashFlowMove, cls).__setup__()
        cls._order = [
            ('planned_date', 'DESC'),
            ('id', 'DESC'),
            ]

    @classmethod
    def __register__(cls, module_name):
        table = cls.__table_handler__(module_name)

        # rename managed into system_computed
        if (table.column_exist('managed')
                and not table.column_exist('system_computed')):
            table.column_rename('managed', 'system_computed')
        super(CashFlowMove, cls).__register__(module_name)

    @staticmethod
    def default_issue_date():
        return Pool().get('ir.date').today()

    @staticmethod
    def default_company():
        return Transaction().context.get('company')

    @classmethod
    def _get_origin(cls):
        models = dict(Pool().iterobject())
        return [name for name in ('account.move.line', 'sale.sale',
                'purchase.purchase') if name in models]

    @classmethod
    def get_origin(cls):
        Model = Pool().get('ir.model')
        return [('', '')] + [(m, Model.get_name(m)) for m in cls._get_origin()]

    @classmethod
    def get_party_required(cls, cashes, name):
        res = dict((x.id, False) for x in cashes)
        for cash in cashes:
            res[cash.id] = cash.account.party_required if cash.account else False
        return res

    @classmethod
    def get_planned_date_less_today(cls, cashes, name):
        # PYSON LESS Date https://bugs.tryton.org/issue4879
        Date = Pool().get('ir.date')
        today = Date().today()
        res = dict((x.id, False) for x in cashes)
        for cash in cashes:
            res[cash.id] = (cash.planned_date < today
                and not (cash.system_computed and not cash.origin))
        return res

    @classmethod
    def view_attributes(cls):
        return [
            ('/tree', 'visual', If(Eval('planned_date_less_today'),
                    'warning', '')),
            ]

    @classmethod
    def copy(cls, moves, default=None):
        if default is None:
            default = {}
        else:
            default = default.copy()
        default.setdefault('system_computed', False)
        return super().copy(moves, default)


class CashFlowUpdateCalculate(ModelView):
    'Cash Flow Update'
    __name__ = 'account.cashflow.move.update.start'
    date = fields.Date('Date', required=True)
    include_overdue = fields.Boolean('Include Earlier Overdue Items',
        help="Also include outstanding items already overdue and due before "
        "the selected date.")
    invoices = fields.Boolean('Invoices',
        help="Include outstanding amounts from posted, unreconciled entries "
        "with a due date.")
    sales = fields.Boolean('Sales',
        help="Include expected receipts for uninvoiced quantities on "
        "confirmed sales orders and those in progress.")
    purchases = fields.Boolean('Purchases',
        help="Include expected payments for uninvoiced quantities on "
        "confirmed purchase orders and those in progress.")

    @classmethod
    def view_attributes(cls):
        models = dict(Pool().iterobject())
        return [
            ('//group[@id="sales"]', 'states',
                {'invisible': 'sale.sale' not in models}),
            ('//group[@id="purchases"]', 'states',
                {'invisible': 'purchase.purchase' not in models}),
            ]

    @staticmethod
    def default_date():
        return Pool().get('ir.date').today()

    @staticmethod
    def default_include_overdue():
        return True

    @staticmethod
    def default_invoices():
        return True


class CashFlowUpdate(Wizard):
    'Cash Flow Update'
    __name__ = 'account.cashflow.move.update'
    start = StateView(
        'account.cashflow.move.update.start',
        'account_cashflow.move_update_start_view_form', [
            Button('Cancel', 'end', 'tryton-cancel'),
            Button('Calculate', 'calculate', 'tryton-ok', default=True),
        ])
    calculate = StateTransition()
    open_ = StateAction('account_cashflow.act_cash_move_reports_form')

    def transition_calculate(self):
        pool = Pool()
        Company = pool.get('company.company')
        Date = pool.get('ir.date')
        CashFlowMove = pool.get('account.cashflow.move')
        BankAccountCashflow = pool.get('bank.account.cashflow')

        company = Company(Transaction().context['company'])
        CashFlowMove.delete(CashFlowMove.search([
                    ('company', '=', company.id),
                    ('system_computed', '=', True),
                    ]))

        cashflow_accounts = BankAccountCashflow.search([
            ('company', '=', company.id),
            ('bank_account.active', '=', True),
            ('account', '!=', None),
            ])
        Account = pool.get('account.account')
        accounts = {c.account.id for c in cashflow_accounts
            if c.account and c.account.company == company}
        moves = []
        today = Date.today()
        with Transaction().set_context(date=today, posted=True):
            for account in Account.browse(sorted(accounts)):
                moves.append(CashFlowMove(
                        issue_date=today, planned_date=today,
                        bank_account=account, amount=account.balance,
                        system_computed=True, company=company))

        sources = []
        if self.start.invoices:
            sources.append(self._open_maturities(company))
        if self.start.sales:
            sources.append(self._orders(company, 'sale.sale'))
        if self.start.purchases:
            sources.append(self._orders(company, 'purchase.purchase'))
        # Allocate payments before filtering out earlier maturities.
        for source in sources:
            for move in source:
                if (move.planned_date >= self.start.date
                        or (self.start.include_overdue
                            and move.planned_date < today)):
                    moves.append(move)

        CashFlowMove.save(moves)
        self.cash_flow_moves = moves
        return 'open_'

    def _open_maturities(self, company):
        pool = Pool()
        Line = pool.get('account.move.line')
        Invoice = pool.get('account.invoice')
        Move = pool.get('account.cashflow.move')
        payments = {}
        for line in Line.search([
                    ('move.company', '=', company.id),
                    ('move.state', '=', 'posted'),
                    ('maturity_date', '!=', None),
                    ('reconciliation', '=', None),
                    ('invoice_payment', '=', None),
                    ], order=[('maturity_date', 'ASC'), ('id', 'ASC')]):
            amount = line.debit - line.credit
            invoice = line.move.origin
            if isinstance(invoice, Invoice) and line.account == invoice.account:
                # Apply unreconciled partial payments to the oldest terms first.
                if invoice not in payments:
                    payments[invoice] = sum(
                        p.credit - p.debit for p in invoice.payment_lines
                        if not p.reconciliation and p.move.state == 'posted')
                paid = payments[invoice]
                if amount * paid > 0:
                    applied = min(amount, paid, key=abs)
                    amount -= applied
                    payments[invoice] -= applied
            if amount:
                yield Move(company=company, system_computed=True,
                    issue_date=line.date, planned_date=line.maturity_date,
                    description=line.description, account=line.account,
                    bank_account=(line.bank_account.account
                        if line.bank_account else None),
                    party=line.party, amount=amount, origin=line)

    def _orders(self, company, model):
        pool = Pool()
        Order = pool.get(model)
        Tax = pool.get('account.tax')
        Currency = pool.get('currency.currency')
        Move = pool.get('account.cashflow.move')
        sale = model == 'sale.sale'
        for order in Order.search([
                    ('company', '=', company.id),
                    ('state', 'in', ['confirmed', 'processing']),
                    ]):
            party = order.invoice_party or order.party
            term = order.payment_term or (party.customer_payment_term
                if sale else party.supplier_payment_term)
            payment_days = getattr(party, 'customer_payment_days' if sale
                else 'supplier_payment_days', None) or ''
            payment_days = [int(day) for day in payment_days.split()]
            date = order.sale_date if sale else order.purchase_date
            totals = defaultdict(Decimal)
            for line in order.lines:
                if line.type != 'line':
                    continue
                quantity = line.quantity - line._get_invoiced_quantity()
                if line.unit:
                    quantity = line.unit.round(quantity)
                if quantity * line.quantity <= 0:
                    continue
                if sale:
                    delivery = order.shipping_date or line.shipping_date
                else:
                    delivery = (line.delivery_date_store or order.delivery_date
                        or line.delivery_date)
                delivery = delivery or date
                taxes = Tax.compute(line.taxes, line.unit_price, quantity,
                    delivery)
                amount = line.unit_price * Decimal(str(quantity))
                totals[delivery] += order.currency.round(amount) + sum(
                    order.currency.round(t['amount']) for t in taxes)
            for delivery, total in totals.items():
                if not sale:
                    total = -total
                with Transaction().set_context(account_payment_days=payment_days):
                    terms = (term.compute(total, order.currency, delivery)
                        if term else [(delivery, total)])
                for maturity, amount in terms:
                    with Transaction().set_context(date=date):
                        amount = Currency.compute(order.currency, amount,
                            company.currency)
                    if amount:
                        yield Move(company=company, system_computed=True,
                            issue_date=date, planned_date=maturity,
                            description=order.rec_name, party=party,
                            account=(party.account_receivable_used if sale
                                else party.account_payable_used),
                            amount=amount, origin=order)

    def do_open_(self, action):
        action['pyson_domain'] = PYSONEncoder().encode([
                ('id', 'in', [x.id for x in self.cash_flow_moves]),
                ])
        return action, {}


class CashFlowLineForecastContext(ModelView):
    'Cash Flow Line Forecast Context'
    __name__ = 'account.cashflow.line.forecast.context'
    cumulate_by_bank_account = fields.Boolean('Cumulate by Bank Account')
    cumulate_by_party = fields.Boolean('Cumulate by Party')


class CashFlowLineForecast(ModelSQL, ModelView):
    'Cash Flow Line Forecast'
    __name__ = 'account.cashflow.line.forecast'
    planned_date = fields.Date('Planned Date')
    issue_date = fields.Date('Date')
    description = fields.Char('Description')
    bank_account = fields.Many2One('account.account', 'Bank Account')
    party = fields.Many2One('party.party', "Party",
        context={
            'company': Eval('company', -1),
            },
        depends=['company'])
    account = fields.Many2One('account.account', 'Account')
    origin = fields.Reference('Origin', selection='get_origin', readonly=True)
    system_computed = fields.Boolean('System Computed')
    amount = fields.Numeric('Amount', digits=(16, 2))
    balance = fields.Numeric('Balance', digits=(16, 2))
    opening = fields.Boolean('Opening Balance')
    overdue = fields.Boolean('Overdue')
    company = fields.Many2One('company.company', 'Company', required=True,
        domain=[
            ('id', If(Eval('context', {}).contains('company'), '=', '!='),
                Eval('context', {}).get('company', -1)),
            ])

    @staticmethod
    def default_company():
        return Transaction().context.get('company')

    @classmethod
    def __setup__(cls):
        super(CashFlowLineForecast, cls).__setup__()
        cls._order = [('opening', 'DESC'), ('planned_date', 'ASC'),
            ('id', 'ASC')]

    @classmethod
    def view_attributes(cls):
        return [('/tree', 'visual', If(Eval('balance', 0) < 0, 'danger',
                    If(Eval('overdue'), 'warning', '')))]

    @classmethod
    def __register__(cls, module_name):
        table = cls.__table_handler__(module_name)

        # rename managed into system_computed
        if (table.column_exist('managed')
                and not table.column_exist('system_computed')):
            table.column_rename('managed', 'system_computed')
        super(CashFlowLineForecast, cls).__register__(module_name)

    @classmethod
    def get_origin(cls):
        return Pool().get('account.cashflow.move').get_origin()

    @classmethod
    def table_query(cls):
        pool = Pool()
        User = pool.get('res.user')
        user_id = Transaction().user
        user = User(user_id)
        if user.company:
            company_id = Transaction().context.get('company', user.company.id)
        else:
            company_id = None

        CashFlowMove = pool.get('account.cashflow.move')
        cash_flow_move_table = CashFlowMove.__table__()

        context = Transaction().context
        table = cash_flow_move_table
        opening = table.system_computed & (table.origin == Null)
        overdue = (table.planned_date < pool.get('ir.date').today()) & ~opening
        partitions = []
        if context.get('cumulate_by_bank_account'):
            partitions.append(table.bank_account)
        if context.get('cumulate_by_party'):
            partitions.append(table.party)
        balance = Sum(table.amount, window=Window(partitions,
                order_by=[opening.desc, table.planned_date.asc, table.id]))

        columns = [
            cash_flow_move_table.id,
            cash_flow_move_table.write_uid,
            cash_flow_move_table.create_uid,
            cash_flow_move_table.write_date,
            cash_flow_move_table.create_date,
            cash_flow_move_table.issue_date.as_('issue_date'),
            cash_flow_move_table.planned_date.as_('planned_date'),
            cash_flow_move_table.company,
            cash_flow_move_table.description.as_('description'),
            cash_flow_move_table.bank_account.as_('bank_account'),
            cash_flow_move_table.party.as_('party'),
            cash_flow_move_table.amount.as_('amount'),
            cash_flow_move_table.account.as_('account'),
            cash_flow_move_table.origin.as_('origin'),
            cash_flow_move_table.system_computed.as_('system_computed'),
            opening.as_('opening'),
            overdue.as_('overdue'),
            balance.as_('balance'),
            ]
        select = cash_flow_move_table.select(*columns)
        select.where = cash_flow_move_table.company == company_id
        return select

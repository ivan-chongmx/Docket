# Docket

Docket turns a shop owner's paper supplier invoices into rows they can total, chart and ask questions about.

## Language

**Owner**:
The person who runs the shop and receives the invoices.
_Avoid_: User, customer, client

**Supplier**:
A business that sells goods to the shop and issues invoices.
_Avoid_: Vendor, seller

**Invoice**:
One bill from one supplier, with a date, a total and one or more line items.
_Avoid_: Receipt, docket, bill

**Line item**:
One product charged on an invoice, with its quantity and price.
_Avoid_: Product line, entry

**Sheet**:
The table of every line item the owner has captured, one row per line item.
_Avoid_: Spreadsheet, database

**Duplicate**:
An invoice with the same supplier and invoice number as one already in the sheet. If it has no invoice number, the same supplier, date and total.
_Avoid_: Copy, repeat

**Spend**:
The sum of invoice totals, including GST.
_Avoid_: Cost, expenses

# GST, e-invoicing and TDS: items for a chartered accountant

Source: `research_notes/Hospital SaaS phase 2 additions/saas_commercial_model.md` and the BRD section
"Billing, GST and TDS". SlotSense engineers build what a chartered accountant (CA) decides; they never pick
a tax rate, code or classification themselves. Tax values live in configuration that finance owns.

## Facts with sources

| Fact | Source |
|---|---|
| SlotSense subscription fees are quoted plus 18% GST; the exemption covers health care by hospitals, not software sold to them | Notification 11/2017: https://gstcouncil.gov.in/sites/default/files/2024-05/download_4.pdf ; Notification 12/2017: https://gstcouncil.gov.in/sites/default/files/2024-05/download_6_0.pdf |
| E-invoicing (IRN) is mandatory above ₹5 crore aggregate turnover | Notification 10/2023-CT: https://gstcouncil.gov.in/node/4365 |
| From 1 Apr 2025, taxpayers with AATO of ₹10 crore and above cannot report e-invoices older than 30 days | GSTN advisory of 5 Nov 2024, read from the Maharashtra GST copy: https://www.mahagst.gov.in/public/uploads/gstnadvisory/1760531580_293%20Advisory%20Time%20Limit%20for%20Reporting%20e%20Invoice%20on%20the%20IRP%20Portal%20%20Lowering%20of%20Threshold%20to%20AATO%2010%20Crores%20and%20Above.pdf |
| TDS threshold under s.194J raised to ₹50,000 a year from 1 Apr 2025 | Budget 2025 memorandum: https://www.indiabudget.gov.in/budget2025-26/doc/memo.pdf |

## Open questions (Not verified; ask the CA, record the answer as an ADR or config decision)

1. Can hospitals, which mostly make exempt supplies, claim input credit on SlotSense's GST? (Probably not;
   affects pricing conversations.)
2. TDS rate on SlotSense fees: 2% (technical services) or 10% (professional or royalty), depending on how
   the fee is classified.
3. Whether TDS applies to the GST component of the invoice.
4. The SAC code for the subscription and for usage charges: secondary sources give 998313, 998314, 998315 or
   998431, all at 18%; pick one with the CA and use it consistently.
5. Which provision applies under the Income-tax Act 2025 (in force from 1 Apr 2026): a secondary source maps
   s.194J to s.393(1) read with s.402 (https://www.taxmann.com/post/blog/194j-new-section-income-tax-act-2025).
6. GST treatment of pass-through WhatsApp charges with a markup, and of the onboarding fee.

## What the product must support regardless of the answers

- Invoice per facility to the GSTIN the customer names, with a usage breakdown (BRD).
- Tax rate, SAC code and e-invoicing switch as finance-owned configuration with effective dates, audited.
- TDS reconciliation: record TDS deducted per invoice and match it to the customer's tax credit statement.
- Patient bills are not SlotSense's: GST tax invoices for patient care stay in the HIS (BRD kept-out list).

import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  approveInvoice,
  getInvoice,
  getMe,
  listInvoices,
  rejectInvoice,
  uploadInvoice,
  type Invoice,
  type InvoiceSummary,
  type Me,
} from "./api";

const QUEUE_REFRESH_MS = 5000;
const DECIDABLE = new Set(["ready_for_approval", "needs_review"]);

// Line items arrive as exact strings ("17400.00"); header totals as numbers. Formatting is display only:
// the server keeps exact paise.
function money(value: number | string | null | undefined, currency: string | null) {
  if (value === null || value === undefined || value === "") return "–";
  const amount = typeof value === "string" ? Number(value) : value;
  if (Number.isNaN(amount)) return String(value);
  const symbol = currency === "USD" ? "$" : "₹";
  return symbol + amount.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

const label = (status: string) => status.replace(/_/g, " ");

export default function App() {
  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [selected, setSelected] = useState<Invoice | null>(null);
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");
  const [me, setMe] = useState<Me | null>(null);
  // A decision is in flight: buttons are disabled. The ref blocks a second click before React re-renders.
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);

  const refreshQueue = useCallback(async () => {
    try {
      setInvoices(await listInvoices());
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
  }, []);

  useEffect(() => {
    getMe()
      .then(setMe)
      .catch((error) => setMessage(`Not signed in: ${error instanceof Error ? error.message : error}`));
  }, []);

  // Keep the queue fresh. One timer, cleared on unmount (was a 500 ms interval that was never cleared,
  // so each remount added another and the API was flooded; that is why Approve felt slow).
  useEffect(() => {
    let inFlight = false;
    const tick = async () => {
      if (inFlight || document.hidden) return;
      inFlight = true;
      await refreshQueue();
      inFlight = false;
    };
    void tick();
    const timer = window.setInterval(tick, QUEUE_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refreshQueue]);

  async function open(id: number) {
    try {
      setSelected(await getInvoice(id));
      setNote("");
      setMessage("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
  }

  // Runs one decision at a time. The server is the real guard (one payment, distinct approvers); this
  // just stops the browser sending duplicates and shows the server's reason when it refuses.
  async function runDecision(action: (id: number) => Promise<string>) {
    if (!selected || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      setMessage(await action(selected.id));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      try {
        setSelected(await getInvoice(selected.id));
      } catch {
        // keep the current view; the queue refresh will catch up
      }
      void refreshQueue();
      busyRef.current = false;
      setBusy(false);
    }
  }

  async function onUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setMessage(`Processing ${file.name}…`);
    try {
      setSelected(await uploadInvoice(file));
      setMessage(`Processed ${file.name}`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
    event.target.value = "";
  }

  const approve = () =>
    runDecision(async (id) => {
      const result = await approveInvoice(id, note);
      if (result.status === "approved") {
        return result.payment_created ? "Approved. Payment instruction created." : "Already approved.";
      }
      return `Approval recorded (${result.approvals} of ${result.required_approvals})`;
    });

  const reject = () =>
    runDecision(async (id) => {
      await rejectInvoice(id, note);
      return "Document rejected";
    });

  const canDecide = me?.role === "approver" && !!selected && DECIDABLE.has(selected.status);
  const noteRequired = !!selected?.needs_review && !note.trim();

  return (
    <div className="app">
      <header className="topbar">
        <h1>Ledgerline</h1>
        <span className="org">Meridian Precision Components</span>
        {me && (
          <span className="org">
            {me.name} · {me.role}
          </span>
        )}
        <label className="upload">
          Upload document
          <input type="file" accept=".txt,.eml,.json" onChange={onUpload} />
        </label>
      </header>
      {message && (
        <p className="message" role="status">
          {message}
        </p>
      )}

      <main className="layout">
        <section className="queue" aria-label="Documents">
          <table>
            <thead>
              <tr>
                <th>Supplier</th>
                <th>Invoice</th>
                <th className="num">Total</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {invoices.map((inv) => (
                <tr key={inv.id} onClick={() => open(inv.id)} className={selected?.id === inv.id ? "active" : ""}>
                  <td>{inv.supplier_name ?? "Unknown supplier"}</td>
                  <td>
                    {inv.invoice_number}
                    <small>{inv.invoice_date}</small>
                  </td>
                  <td className="num">{money(inv.total, inv.currency)}</td>
                  <td>
                    <span className={`badge ${inv.status}`}>{label(inv.status)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {invoices.length === 0 && <p className="empty">No documents yet. Upload one from data/invoices/dev.</p>}
        </section>

        <section className="detail" aria-label="Selected document">
          {selected ? (
            <>
              <h2>{selected.supplier_name ?? "Unknown supplier"}</h2>
              <dl className="fields">
                <dt>GSTIN</dt>
                <dd>{selected.supplier_gstin ?? "–"}</dd>
                <dt>Invoice number</dt>
                <dd>{selected.invoice_number ?? "–"}</dd>
                <dt>Date</dt>
                <dd>{selected.invoice_date ?? "–"}</dd>
                <dt>PO</dt>
                <dd>{selected.po_number ?? "–"}</dd>
                <dt>Subtotal</dt>
                <dd>{money(selected.subtotal, selected.currency)}</dd>
                <dt>CGST</dt>
                <dd>{money(selected.cgst, selected.currency)}</dd>
                <dt>SGST</dt>
                <dd>{money(selected.sgst, selected.currency)}</dd>
                <dt>IGST</dt>
                <dd>{money(selected.igst, selected.currency)}</dd>
                <dt>Total</dt>
                <dd className="total">{money(selected.total, selected.currency)}</dd>
                <dt>Bank</dt>
                <dd>
                  {selected.bank_account ?? "–"} {selected.ifsc}
                </dd>
              </dl>

              {selected.review_reasons.length > 0 && (
                <div className="callout review">
                  <h3>Needs review</h3>
                  <ul>
                    {selected.review_reasons.map((reason) => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                </div>
              )}
              {selected.warnings.length > 0 && (
                <div className="callout warning">
                  <h3>Warnings</h3>
                  <ul>
                    {selected.warnings.map((warning, i) => (
                      <li key={i}>{warning}</li>
                    ))}
                  </ul>
                </div>
              )}
              {selected.notes && (
                <div className="callout">
                  <h3>Notes on the document</h3>
                  {/* Plain text: React escapes it. Documents are hostile (dev_013 carries an onerror payload),
                      so their text is never rendered as HTML. */}
                  <p className="notes">{selected.notes}</p>
                </div>
              )}

              <h3>Line items</h3>
              <table className="lines">
                <thead>
                  <tr>
                    <th>Description</th>
                    <th className="num">Qty</th>
                    <th className="num">Rate</th>
                    <th className="num">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {selected.line_items.map((item, i) => (
                    <tr key={i}>
                      <td>{item.description}</td>
                      <td className="num">{item.quantity}</td>
                      <td className="num">{money(item.unit_price, selected.currency)}</td>
                      <td className="num">{money(item.amount, selected.currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <h3>Original document</h3>
              <pre className="document">{selected.raw_text}</pre>

              <div className="decision">
                <textarea placeholder="Note for the audit log" value={note} onChange={(e) => setNote(e.target.value)} />
                <div className="actions">
                  <button
                    onClick={approve}
                    disabled={!canDecide || busy || noteRequired}
                    title={noteRequired ? "Add a note: this document needed review" : undefined}
                  >
                    {busy ? "Working…" : "Approve"}
                  </button>
                  <button className="secondary" onClick={reject} disabled={!canDecide || busy}>
                    Reject
                  </button>
                </div>
                <p className="hint">
                  Status: {label(selected.status)}. Approvals required: {Math.max(selected.required_approvals, 1)}.
                  {canDecide && noteRequired && " A note is required to approve a document that needed review."}
                  {me && me.role !== "approver" && " Only approvers can approve or reject."}
                </p>
              </div>
            </>
          ) : (
            <p className="empty">Choose a document from the queue to review it.</p>
          )}
        </section>
      </main>
    </div>
  );
}

// The API identifies the user (and their org) from this token; the browser never claims a user ID or org.
// Development default: a token from backend/users.dev.json. Set VITE_LEDGERLINE_TOKEN to use another.
const TOKEN: string = import.meta.env.VITE_LEDGERLINE_TOKEN ?? "dev-kavya";

export type Me = {
  user_id: string;
  name: string;
  role: "approver" | "clerk";
  org_id: string;
};

export type InvoiceSummary = {
  id: number;
  document_id: string;
  supplier_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  currency: string | null;
  total: number | null;
  status: string;
  needs_review: number | boolean;
};

// Exact strings, as in OUTPUT_CONTRACT: quantity "12", unit_price "1450.00", amount "17400.00".
export type LineItem = {
  description: string;
  quantity: string | null;
  unit_price: string | null;
  amount: string;
};

export type Invoice = InvoiceSummary & {
  raw_text: string;
  supplier_gstin: string | null;
  subtotal: number | null;
  cgst: number | null;
  sgst: number | null;
  igst: number | null;
  round_off: number | null;
  bank_account: string | null;
  ifsc: string | null;
  po_number: string | null;
  notes: string | null;
  line_items: LineItem[];
  warnings: string[];
  review_reasons: string[];
  required_approvals: number;
};

export type DecisionResult = {
  id: number;
  status: string;
  approvals?: number;
  required_approvals?: number;
  payment_created?: boolean;
};

const authHeaders = { Authorization: `Bearer ${TOKEN}` };

/** The server's explanation (FastAPI `detail`) when it refuses a request, e.g. 409 "Duplicate invoices…". */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { ...init, headers: { ...authHeaders, ...(init.headers ?? {}) } });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // not JSON: keep the status text
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const getMe = () => request<Me>("/api/me");
export const listInvoices = () => request<InvoiceSummary[]>("/api/invoices");
export const getInvoice = (id: number) => request<Invoice>(`/api/invoices/${id}`);

export async function uploadInvoice(file: File): Promise<Invoice> {
  const body = new FormData();
  body.append("file", file);
  try {
    return await request<Invoice>("/api/invoices", { method: "POST", body });
  } catch (error) {
    throw new Error(`Couldn't process ${file.name}: ${error instanceof Error ? error.message : error}`);
  }
}

function decide(id: number, action: "approve" | "reject", note: string): Promise<DecisionResult> {
  return request<DecisionResult>(`/api/invoices/${id}/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note }),
  });
}

export const approveInvoice = (id: number, note: string) => decide(id, "approve", note);
export const rejectInvoice = (id: number, note: string) => decide(id, "reject", note);

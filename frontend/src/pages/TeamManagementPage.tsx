import {
  Building2,
  CalendarCheck,
  Edit3,
  Eye,
  Plus,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Users,
  Wallet,
} from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { ActionMenu } from "../components/common/ActionMenu";
import { Button } from "../components/common/Button";
import { EmptyState, ErrorState, LoadingState } from "../components/common/StateFeedback";
import { useAuth } from "../context/AuthContext";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchPublicBranches } from "../services/publicApi";
import {
  correctSalaryPayment,
  createSalaryPayment,
  createTeamEmployee,
  fetchSalaryPayments,
  fetchTeamEmployeeDetail,
  fetchTeamEmployees,
  fetchTeamMeta,
  fetchTeamSummary,
  recordTeamAttendance,
  updateTeamEmployee,
  updateTeamEmployeePermissions,
  updateTeamEmployeeStatus,
  voidSalaryPayment,
} from "../services/teamApi";
import type { StaffPermissions, TeamEmployee, TeamSalaryPaymentRecord } from "../types/api";
import { formatInr } from "../utils/format";

function getTodayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

function getCurrentMonthIso(): string {
  return new Date().toISOString().slice(0, 7);
}

function genRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `pay-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export function TeamManagementPage() {
  const { user } = useAuth();
  const isOwner = user?.role === "owner";

  const [branchFilter, setBranchFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [payPeriod, setPayPeriod] = useState<string>(getCurrentMonthIso());
  const [attendanceDate, setAttendanceDate] = useState<string>(getTodayIso());

  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  // Add / Edit Employee Modal
  const [empModalOpen, setEmpModalOpen] = useState(false);
  const [editingEmp, setEditingEmp] = useState<TeamEmployee | null>(null);
  const [empBranchId, setEmpBranchId] = useState<string>("");
  const [empName, setEmpName] = useState("");
  const [empPhone, setEmpPhone] = useState("");
  const [empEmail, setEmpEmail] = useState("");
  const [empAddress, setEmpAddress] = useState("");
  const [empEmergencyName, setEmpEmergencyName] = useState("");
  const [empEmergencyPhone, setEmpEmergencyPhone] = useState("");
  const [empRole, setEmpRole] = useState("Front Desk");
  const [empJoiningDate, setEmpJoiningDate] = useState(getTodayIso());
  const [empSalary, setEmpSalary] = useState("");
  const [empNotes, setEmpNotes] = useState("");
  const [savingEmp, setSavingEmp] = useState(false);

  // Salary Payment Modal
  const [salaryTarget, setSalaryTarget] = useState<TeamEmployee | null>(null);
  const [salAmount, setSalAmount] = useState("");
  const [salDate, setSalDate] = useState(getTodayIso());
  const [salMethod, setSalMethod] = useState("Bank Transfer");
  const [salRef, setSalRef] = useState("");
  const [salNotes, setSalNotes] = useState("");
  const [savingSalary, setSavingSalary] = useState(false);

  // Offboarding / Reactivation Modal
  const [statusTarget, setStatusTarget] = useState<TeamEmployee | null>(null);
  const [statusNextState, setStatusNextState] = useState<"active" | "inactive" | "terminated">("inactive");
  const [statusReason, setStatusReason] = useState("");
  const [statusTermDate, setStatusTermDate] = useState(getTodayIso());
  const [savingStatus, setSavingStatus] = useState(false);

  // Employee Details Modal
  const [detailTargetId, setDetailTargetId] = useState<number | null>(null);

  // Salary Payment Void & Correction Modals (Owner-only)
  const [voidTarget, setVoidTarget] = useState<TeamSalaryPaymentRecord | null>(null);
  const [voidReason, setVoidReason] = useState("");
  const [savingVoid, setSavingVoid] = useState(false);

  const [correctTarget, setCorrectTarget] = useState<TeamSalaryPaymentRecord | null>(null);
  const [corrAmount, setCorrAmount] = useState("");
  const [corrMethod, setCorrMethod] = useState("Bank Transfer");
  const [corrDate, setCorrDate] = useState(getTodayIso());
  const [corrPeriod, setCorrPeriod] = useState(getCurrentMonthIso());
  const [corrRef, setCorrRef] = useState("");
  const [corrNotes, setCorrNotes] = useState("");
  const [corrReason, setCorrReason] = useState("");
  const [savingCorrection, setSavingCorrection] = useState(false);

  const effectiveBranchId = useMemo(() => {
    if (!isOwner) return user?.branch_id ?? null;
    const parsed = Number(branchFilter);
    return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
  }, [isOwner, user?.branch_id, branchFilter]);

  const branchesState = useAsyncData((signal) => fetchPublicBranches(signal), []);
  const metaState = useAsyncData((signal) => fetchTeamMeta(signal), []);
  const summaryState = useAsyncData(
    (signal) => fetchTeamSummary({ branch_id: effectiveBranchId, pay_period: payPeriod }, signal),
    [effectiveBranchId, payPeriod]
  );
  const employeesState = useAsyncData(
    (signal) =>
      fetchTeamEmployees(
        {
          branch_id: effectiveBranchId,
          employment_status: statusFilter || undefined,
          pay_period: payPeriod,
          q: searchQuery || undefined,
        },
        signal
      ),
    [effectiveBranchId, statusFilter, payPeriod, searchQuery]
  );
  const salaryLedgerState = useAsyncData(
    (signal) =>
      fetchSalaryPayments({ branch_id: effectiveBranchId, pay_period: payPeriod, limit: 25 }, signal),
    [effectiveBranchId, payPeriod]
  );

  const reloadAll = () => {
    summaryState.reload();
    employeesState.reload();
    salaryLedgerState.reload();
  };

  const openAddEmployee = () => {
    setFeedback(null);
    setEditingEmp(null);
    setEmpBranchId(
      effectiveBranchId ? String(effectiveBranchId) : String(branchesState.data?.[0]?.id ?? "")
    );
    setEmpName("");
    setEmpPhone("");
    setEmpEmail("");
    setEmpAddress("");
    setEmpEmergencyName("");
    setEmpEmergencyPhone("");
    setEmpRole("Front Desk");
    setEmpJoiningDate(getTodayIso());
    setEmpSalary("");
    setEmpNotes("");
    setEmpModalOpen(true);
  };

  const openEditEmployee = (emp: TeamEmployee) => {
    setFeedback(null);
    setEditingEmp(emp);
    setEmpBranchId(String(emp.branch_id));
    setEmpName(emp.full_name);
    setEmpPhone(emp.phone);
    setEmpEmail(emp.email ?? "");
    setEmpAddress(emp.address ?? "");
    setEmpEmergencyName(emp.emergency_contact_name ?? "");
    setEmpEmergencyPhone(emp.emergency_contact_phone ?? "");
    setEmpRole(emp.job_role);
    setEmpJoiningDate(emp.joining_date);
    setEmpSalary(String(emp.monthly_salary));
    setEmpNotes(emp.notes ?? "");
    setEmpModalOpen(true);
  };

  const handleSaveEmployee = async (e: FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    const salaryNum = Number(empSalary);
    if (!empName.trim() || !empPhone.trim() || !Number.isFinite(salaryNum) || salaryNum < 0) {
      setFeedback({ type: "error", text: "Provide full name, phone number, and valid salary >= 0." });
      return;
    }

    setSavingEmp(true);
    try {
      const payload = {
        branch_id: editingEmp ? undefined : isOwner ? Number(empBranchId) : user?.branch_id ?? undefined,
        full_name: empName.trim(),
        phone: empPhone.trim(),
        email: empEmail.trim() || null,
        address: empAddress.trim() || null,
        emergency_contact_name: empEmergencyName.trim() || null,
        emergency_contact_phone: empEmergencyPhone.trim() || null,
        job_role: empRole,
        joining_date: empJoiningDate,
        monthly_salary: salaryNum,
        notes: empNotes.trim() || null,
      };
      const resp = editingEmp
        ? await updateTeamEmployee(editingEmp.id, payload)
        : await createTeamEmployee(payload);
      setEmpModalOpen(false);
      setFeedback({ type: "success", text: resp.message });
      reloadAll();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not save staff record.",
      });
    } finally {
      setSavingEmp(false);
    }
  };

  const employeeDetailState = useAsyncData(
    (signal) =>
      detailTargetId ? fetchTeamEmployeeDetail(detailTargetId, signal) : Promise.resolve(null),
    [detailTargetId]
  );

  const openStatusModal = (emp: TeamEmployee) => {
    setFeedback(null);
    setStatusTarget(emp);
    setStatusNextState(emp.employment_status === "active" ? "inactive" : "active");
    setStatusReason("");
    setStatusTermDate(getTodayIso());
  };

  const handleSaveEmployeeStatus = async (e: FormEvent) => {
    e.preventDefault();
    if (!statusTarget) return;
    if (statusNextState !== "active" && statusReason.trim().length < 3) {
      setFeedback({
        type: "error",
        text: "Please enter a clear reason (at least 3 characters) before deactivating or terminating staff.",
      });
      return;
    }
    setSavingStatus(true);
    setFeedback(null);
    try {
      const resp = await updateTeamEmployeeStatus(statusTarget.id, {
        employment_status: statusNextState,
        reason: statusReason.trim() || undefined,
        termination_date: statusNextState === "terminated" ? statusTermDate : undefined,
      });
      setStatusTarget(null);
      setFeedback({ type: "success", text: resp.message });
      reloadAll();
      if (detailTargetId === resp.employee.id) {
        employeeDetailState.reload();
      }
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not update employment status.",
      });
    } finally {
      setSavingStatus(false);
    }
  };

  const handleOpenVoidModal = (sp: TeamSalaryPaymentRecord) => {
    setFeedback(null);
    setVoidTarget(sp);
    setVoidReason("");
  };

  const handleConfirmVoidPayment = async (e: FormEvent) => {
    e.preventDefault();
    if (!voidTarget) return;
    if (voidReason.trim().length < 3) {
      setFeedback({ type: "error", text: "A clear void reason (at least 3 characters) is required." });
      return;
    }
    setSavingVoid(true);
    try {
      const resp = await voidSalaryPayment(voidTarget.id, voidReason.trim());
      setVoidTarget(null);
      setFeedback({
        type: "success",
        text: `${resp.message} Updated outstanding balance: ${formatInr(resp.recalculated.salary_outstanding)}.`,
      });
      reloadAll();
      if (detailTargetId) employeeDetailState.reload();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not void salary payment.",
      });
    } finally {
      setSavingVoid(false);
    }
  };

  const handleOpenCorrectModal = (sp: TeamSalaryPaymentRecord) => {
    setFeedback(null);
    setCorrectTarget(sp);
    setCorrAmount(String(sp.amount));
    setCorrMethod(sp.payment_method);
    setCorrDate(sp.payment_date);
    setCorrPeriod(sp.pay_period);
    setCorrRef(sp.payment_reference ?? "");
    setCorrNotes(sp.notes ?? "");
    setCorrReason("");
  };

  const handleConfirmCorrectPayment = async (e: FormEvent) => {
    e.preventDefault();
    if (!correctTarget) return;
    const amt = Number(corrAmount);
    if (!Number.isFinite(amt) || amt <= 0) {
      setFeedback({ type: "error", text: "Replacement amount must be greater than zero." });
      return;
    }
    if (corrReason.trim().length < 3) {
      setFeedback({ type: "error", text: "A correction reason (at least 3 characters) is required." });
      return;
    }
    setSavingCorrection(true);
    try {
      const resp = await correctSalaryPayment(correctTarget.id, {
        reason: corrReason.trim(),
        amount: amt,
        payment_method: corrMethod,
        payment_date: corrDate,
        pay_period: corrPeriod,
        payment_reference: corrRef.trim() || null,
        notes: corrNotes.trim() || null,
      });
      setCorrectTarget(null);
      setFeedback({
        type: "success",
        text: `${resp.message} Updated outstanding balance: ${formatInr(resp.recalculated.salary_outstanding)}.`,
      });
      reloadAll();
      if (detailTargetId) employeeDetailState.reload();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not correct salary payment.",
      });
    } finally {
      setSavingCorrection(false);
    }
  };

  const handleMarkAttendance = async (
    emp: TeamEmployee,
    status: "present" | "absent" | "half_day" | "leave"
  ) => {
    setBusyId(emp.id);
    setFeedback(null);
    try {
      const resp = await recordTeamAttendance({
        staff_id: emp.id,
        attendance_date: attendanceDate,
        status,
      });
      setFeedback({
        type: "success",
        text: `${emp.full_name} marked ${status.replace("_", " ")} (${resp.attendance.attendance_date}).`,
      });
      reloadAll();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not save attendance.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleTogglePermission = async (emp: TeamEmployee, key: keyof StaffPermissions) => {
    if (!isOwner) return;
    setBusyId(emp.id);
    setFeedback(null);
    try {
      const resp = await updateTeamEmployeePermissions(emp.id, {
        [key]: !emp.permissions[key],
      });
      setFeedback({ type: "success", text: resp.message });
      reloadAll();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not update staff permissions.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleOpenSalaryModal = (emp: TeamEmployee) => {
    setFeedback(null);
    setSalaryTarget(emp);
    setSalAmount(emp.salary_outstanding > 0 ? String(emp.salary_outstanding) : String(emp.monthly_salary));
    setSalDate(getTodayIso());
    setSalMethod("Bank Transfer");
    setSalRef("");
    setSalNotes("");
  };

  const handlePaySalary = async (e: FormEvent) => {
    e.preventDefault();
    if (!salaryTarget) return;
    const amt = Number(salAmount);
    if (!Number.isFinite(amt) || amt <= 0) {
      setFeedback({ type: "error", text: "Salary payment amount must be > 0." });
      return;
    }
    setSavingSalary(true);
    try {
      const resp = await createSalaryPayment({
        staff_id: salaryTarget.id,
        pay_period: payPeriod,
        amount: amt,
        payment_date: salDate,
        payment_method: salMethod,
        payment_reference: salRef.trim() || null,
        notes: salNotes.trim() || null,
        client_request_id: genRequestId(),
      });
      setSalaryTarget(null);
      setFeedback({ type: "success", text: resp.message });
      reloadAll();
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Could not record salary payment.",
      });
    } finally {
      setSavingSalary(false);
    }
  };

  const summary = summaryState.data?.summary;
  const employees = employeesState.data?.employees ?? [];

  return (
    <section className="section">
      <div className="container">
        <header className="page-header">
          <div className="page-header-row">
            <div>
              <span className="eyebrow">
                {isOwner ? "Company Workforce & Payroll" : "Branch Staff & Payroll"}
              </span>
              <h1>Property Staff, Attendance &amp; Salary</h1>
              <p className="page-subtitle">
                {isOwner
                  ? "View branch staff directories, salary expenditure, attendance records, and manage operational staff permissions company-wide."
                  : `Manage non-login property staff, attendance, salary disbursements, and outstanding balances strictly for ${
                      user?.branch?.name ?? "your assigned branch"
                    }.`}
              </p>
            </div>
            <div className="ops-inline-badges">
              <Button variant="secondary" size="sm" onClick={reloadAll}>
                <RefreshCw size={15} aria-hidden="true" />
                Refresh
              </Button>
              <Button variant="primary" size="sm" onClick={openAddEmployee}>
                <Plus size={15} aria-hidden="true" />
                Add Staff Member
              </Button>
            </div>
          </div>
        </header>

        {feedback ? (
          <div
            className={`avail-banner ${
              feedback.type === "success" ? "avail-banner-success" : "avail-banner-error"
            }`}
            role={feedback.type === "error" ? "alert" : "status"}
            style={{ marginBottom: "var(--space-4)" }}
          >
            <span>{feedback.text}</span>
          </div>
        ) : null}

        {/* Filters */}
        <div className="filter-bar" style={{ marginBottom: "var(--space-4)" }}>
          {isOwner ? (
            <div className="field-group">
              <label htmlFor="team-branch-filter" className="field-label">Branch</label>
              <select
                id="team-branch-filter"
                className="select"
                value={branchFilter}
                onChange={(e) => setBranchFilter(e.target.value)}
              >
                <option value="">All Branches</option>
                {(branchesState.data ?? []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.name} ({b.code})
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <div className="field-group">
              <span className="field-label">Branch</span>
              <span className="badge badge-gold">
                <Building2 size={13} aria-hidden="true" />
                {user?.branch?.name ?? `Branch #${user?.branch_id}`}
              </span>
            </div>
          )}

          <div className="field-group">
            <label htmlFor="team-pay-period" className="field-label">Pay Period (YYYY-MM)</label>
            <input
              id="team-pay-period"
              type="month"
              className="input"
              value={payPeriod}
              onChange={(e) => setPayPeriod(e.target.value)}
            />
          </div>

          <div className="field-group">
            <label htmlFor="team-att-date" className="field-label">Attendance Date</label>
            <input
              id="team-att-date"
              type="date"
              className="input"
              value={attendanceDate}
              onChange={(e) => setAttendanceDate(e.target.value)}
            />
          </div>

          <div className="field-group">
            <label htmlFor="team-status-filter" className="field-label">Employment Status</label>
            <select
              id="team-status-filter"
              className="select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All (Preserves History)</option>
              <option value="active">Active only</option>
              <option value="inactive">Inactive only</option>
              <option value="terminated">Terminated only</option>
            </select>
          </div>

          <div className="field-group">
            <label htmlFor="team-search" className="field-label">Search Staff</label>
            <input
              id="team-search"
              type="search"
              className="input"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Name, phone, or role..."
            />
          </div>
        </div>

        {/* Compact KPI Strip */}
        {summary ? (
          <div className="ops-kpi-grid" style={{ marginBottom: "var(--space-3)" }}>
            <article className="ops-kpi-card ops-kpi-card-navy">
              <span className="ops-kpi-label">Workforce</span>
              <div className="ops-kpi-value">{summary.active_staff_count}</div>
              <div className="ops-kpi-meta">{summary.inactive_staff_count} inactive preserved</div>
            </article>
            <article className="ops-kpi-card ops-kpi-card-gold">
              <span className="ops-kpi-label">Payroll Paid ({payPeriod})</span>
              <div className="ops-kpi-value">{formatInr(summary.salary_paid)}</div>
              <div className="ops-kpi-meta">Budget: {formatInr(summary.monthly_salary_commitment)}</div>
            </article>
            <article className="ops-kpi-card ops-kpi-card-navy">
              <span className="ops-kpi-label">Salary Outstanding</span>
              <div
                className="ops-kpi-value"
                style={{
                  color:
                    summary.salary_outstanding > 0 ? "var(--color-warning)" : "var(--color-success)",
                }}
              >
                {formatInr(summary.salary_outstanding)}
              </div>
              <div className="ops-kpi-meta">Due in {payPeriod}</div>
            </article>
            <article className="ops-kpi-card ops-kpi-card-gold">
              <span className="ops-kpi-label">Attendance Today</span>
              <div className="ops-kpi-value" style={{ fontSize: "1.05rem" }}>
                {summary.attendance_today.present} Present · {summary.attendance_today.half_day} Half ·{" "}
                {summary.attendance_today.absent + summary.attendance_today.leave} Off
              </div>
            </article>
          </div>
        ) : null}

        {/* Employee Directory */}
        <div className="ops-section-card" style={{ marginBottom: "var(--space-3)" }}>
          <div className="ops-section-header">
            <div>
              <span className="eyebrow">Staff Directory</span>
              <h2 style={{ fontSize: "1.15rem" }}>Property Team Members ({employees.length})</h2>
            </div>
            <Users size={18} aria-hidden="true" />
          </div>

          {employeesState.loading && employees.length === 0 ? (
            <LoadingState label="Loading staff directory..." />
          ) : employeesState.error ? (
            <ErrorState title="Could not load staff" message={employeesState.error} onRetry={reloadAll} />
          ) : employees.length === 0 ? (
            <EmptyState
              icon={<Users size={22} />}
              title="No staff records match filters"
              message="Add property team members to track attendance, roles, and monthly payroll."
            />
          ) : (
            <>
              <div className="ops-table-card ops-desktop-table-only">
                <div className="ops-table-wrap">
                  <table className="ops-table ops-table-compact">
                    <thead>
                      <tr>
                        <th>Staff &amp; Branch</th>
                        <th>Role &amp; Contact</th>
                        <th>Salary ({payPeriod})</th>
                        <th>Attendance ({attendanceDate})</th>
                        <th className="ops-cell-num">Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {employees.map((emp) => {
                        const busy = busyId === emp.id;
                        const permBadges = [
                          emp.permissions.can_manage_front_desk ? "Desk" : null,
                          emp.permissions.can_manage_housekeeping ? "HK" : null,
                          emp.permissions.can_manage_maintenance ? "Maint" : null,
                          emp.permissions.can_handle_cash ? "Cash" : null,
                        ].filter((p): p is string => Boolean(p));

                        const menuItems = [
                          {
                            id: "details",
                            label: isOwner ? "View & Permissions" : "View Details",
                            icon: <Eye size={14} />,
                            onSelect: () => setDetailTargetId(emp.id),
                          },
                          {
                            id: "edit",
                            label: "Edit",
                            icon: <Edit3 size={14} />,
                            onSelect: () => openEditEmployee(emp),
                          },
                          {
                            id: "status",
                            label: emp.is_active ? "Offboard / Deactivate" : "Reactivate",
                            icon: <Power size={14} />,
                            danger: emp.is_active,
                            onSelect: () => openStatusModal(emp),
                          },
                        ];

                        return (
                          <tr key={emp.id}>
                            <td>
                              <div className="ops-cell-primary">{emp.full_name}</div>
                              <div className="ops-inline-badges" style={{ marginTop: "3px" }}>
                                <span
                                  className={`badge ${
                                    emp.employment_status === "active"
                                      ? "badge-success"
                                      : emp.employment_status === "terminated"
                                        ? "badge-danger"
                                        : "badge-warning"
                                  }`}
                                >
                                  {emp.employment_status === "active"
                                    ? "Active"
                                    : emp.employment_status === "terminated"
                                      ? "Terminated"
                                      : "Inactive"}
                                </span>
                                {isOwner && emp.branch ? (
                                  <span className="badge badge-navy">{emp.branch.name}</span>
                                ) : null}
                              </div>
                            </td>
                            <td>
                              <div className="ops-cell-primary">{emp.job_role}</div>
                              <div className="ops-cell-secondary">
                                {emp.phone} · Joined {emp.joining_date}
                              </div>
                              {isOwner && permBadges.length > 0 ? (
                                <div className="ops-cell-secondary">
                                  Access: {permBadges.join(" · ")}
                                </div>
                              ) : null}
                            </td>
                            <td>
                              <div>
                                Base: <strong>{formatInr(emp.monthly_salary)}</strong>
                              </div>
                              <div className="ops-cell-secondary">
                                Paid {formatInr(emp.paid_in_period)} · Due{" "}
                                <strong>{formatInr(emp.salary_outstanding)}</strong>
                              </div>
                            </td>
                            <td>
                              {emp.is_active ? (
                                <select
                                  aria-label={`Attendance for ${emp.full_name}`}
                                  className="select"
                                  style={{ minHeight: "34px", padding: "4px 8px", fontSize: "0.82rem", maxWidth: "136px" }}
                                  disabled={busy}
                                  value={emp.attendance_today ?? ""}
                                  onChange={(e) => {
                                    const next = e.target.value as "present" | "half_day" | "leave" | "absent" | "";
                                    if (next) {
                                      void handleMarkAttendance(emp, next);
                                    }
                                  }}
                                >
                                  <option value="">Mark today…</option>
                                  <option value="present">Present</option>
                                  <option value="half_day">Half Day</option>
                                  <option value="leave">Leave</option>
                                  <option value="absent">Absent</option>
                                </select>
                              ) : (
                                <span className="ops-cell-secondary">Inactive</span>
                              )}
                            </td>
                            <td className="ops-cell-num">
                              <div
                                className="ops-inline-badges"
                                style={{ justifyContent: "flex-end", gap: "6px" }}
                              >
                                <Button
                                  variant="primary"
                                  size="sm"
                                  disabled={busy}
                                  onClick={() => handleOpenSalaryModal(emp)}
                                >
                                  <Wallet size={13} aria-hidden="true" />
                                  Pay Salary
                                </Button>
                                <ActionMenu
                                  label={`More actions for ${emp.full_name}`}
                                  disabled={busy}
                                  items={menuItems}
                                />
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="ops-mobile-list" role="list" aria-label="Property team members list">
                {employees.map((emp) => {
                  const busy = busyId === emp.id;
                  const menuItems = [
                    {
                      id: "details",
                      label: isOwner ? "View & Permissions" : "View Details",
                      icon: <Eye size={14} />,
                      onSelect: () => setDetailTargetId(emp.id),
                    },
                    {
                      id: "edit",
                      label: "Edit",
                      icon: <Edit3 size={14} />,
                      onSelect: () => openEditEmployee(emp),
                    },
                    {
                      id: "status",
                      label: emp.is_active ? "Offboard / Deactivate" : "Reactivate",
                      icon: <Power size={14} />,
                      danger: emp.is_active,
                      onSelect: () => openStatusModal(emp),
                    },
                  ];
                  return (
                    <article key={emp.id} className="ops-mobile-row-card" role="listitem">
                      <div className="ops-mobile-row-header">
                        <div style={{ minWidth: 0 }}>
                          <div className="ops-cell-primary">{emp.full_name}</div>
                          <div className="ops-cell-secondary">
                            {emp.job_role}
                            {isOwner && emp.branch ? ` · ${emp.branch.name}` : ""}
                          </div>
                        </div>
                        <div className="ops-inline-badges" style={{ flexShrink: 0 }}>
                          <span
                            className={`badge ${
                              emp.employment_status === "active"
                                ? "badge-success"
                                : emp.employment_status === "terminated"
                                  ? "badge-danger"
                                  : "badge-warning"
                            }`}
                          >
                            {emp.employment_status === "active"
                              ? "Active"
                              : emp.employment_status === "terminated"
                                ? "Terminated"
                                : "Inactive"}
                          </span>
                          <ActionMenu
                            label={`More actions for ${emp.full_name}`}
                            disabled={busy}
                            items={menuItems}
                          />
                        </div>
                      </div>

                      <div className="ops-mobile-meta-grid">
                        <div>
                          <span className="ops-cell-secondary">Phone</span>
                          <div style={{ fontWeight: 600 }}>{emp.phone}</div>
                        </div>
                        <div>
                          <span className="ops-cell-secondary">Salary ({payPeriod})</span>
                          <div style={{ fontWeight: 600 }}>
                            {formatInr(emp.paid_in_period)} / {formatInr(emp.monthly_salary)}
                          </div>
                          <div className="ops-cell-secondary">
                            Due: {formatInr(emp.salary_outstanding)}
                          </div>
                        </div>
                      </div>

                      <div className="ops-inline-badges" style={{ justifyContent: "space-between", paddingTop: "4px" }}>
                        {emp.is_active ? (
                          <select
                            aria-label={`Attendance for ${emp.full_name}`}
                            className="select"
                            style={{ minHeight: "36px", padding: "4px 8px", fontSize: "0.84rem", flex: 1, minWidth: "120px" }}
                            disabled={busy}
                            value={emp.attendance_today ?? ""}
                            onChange={(e) => {
                              const next = e.target.value as "present" | "half_day" | "leave" | "absent" | "";
                              if (next) {
                                void handleMarkAttendance(emp, next);
                              }
                            }}
                          >
                            <option value="">Attendance…</option>
                            <option value="present">Present</option>
                            <option value="half_day">Half Day</option>
                            <option value="leave">Leave</option>
                            <option value="absent">Absent</option>
                          </select>
                        ) : (
                          <span className="ops-cell-secondary">Inactive</span>
                        )}
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={busy}
                          onClick={() => handleOpenSalaryModal(emp)}
                        >
                          <Wallet size={13} aria-hidden="true" />
                          Pay Salary
                        </Button>
                      </div>
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {/* Owner-Only Branch Payroll Comparison */}
        {isOwner && (summaryState.data?.by_branch?.length ?? 0) > 0 ? (
          <div className="ops-section-card" style={{ marginBottom: "var(--space-3)" }}>
            <span className="eyebrow">Owner Overview</span>
            <h2 style={{ fontSize: "1.15rem" }}>
              Salary Expenditure by Branch ({payPeriod})
            </h2>
            <div className="ops-table-card ops-desktop-table-only">
              <div className="ops-table-wrap">
                <table className="ops-table ops-table-compact">
                  <thead>
                    <tr>
                      <th>Branch</th>
                      <th>Active Staff</th>
                      <th>Monthly Commitment</th>
                      <th>Paid</th>
                      <th>Outstanding</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summaryState.data!.by_branch.map((b) => (
                      <tr key={b.branch_id}>
                        <td><strong>{b.branch_name}</strong> ({b.branch_code})</td>
                        <td>{b.active_staff_count}</td>
                        <td>{formatInr(b.monthly_commitment)}</td>
                        <td>{formatInr(b.salary_paid)}</td>
                        <td><strong>{formatInr(b.salary_outstanding)}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="ops-mobile-list" role="list" aria-label="Branch salary summary">
              {summaryState.data!.by_branch.map((b) => (
                <article key={b.branch_id} className="ops-mobile-row-card" role="listitem">
                  <div className="ops-mobile-row-header">
                    <strong>{b.branch_name}</strong>
                    <span className="badge badge-navy">{b.active_staff_count} staff</span>
                  </div>
                  <div className="ops-mobile-meta-grid">
                    <div>
                      <span className="ops-cell-secondary">Paid / Budget</span>
                      <div style={{ fontWeight: 600 }}>
                        {formatInr(b.salary_paid)} / {formatInr(b.monthly_commitment)}
                      </div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Outstanding</span>
                      <div style={{ fontWeight: 700 }}>{formatInr(b.salary_outstanding)}</div>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          </div>
        ) : null}

        {/* Salary Disbursement History */}
        <div className="ops-section-card">
          <div className="ops-section-header">
            <div>
              <span className="eyebrow">Payroll Ledger</span>
              <h2 style={{ fontSize: "1.15rem" }}>Salary Payment History ({payPeriod})</h2>
            </div>
            <CalendarCheck size={18} aria-hidden="true" />
          </div>
          {(salaryLedgerState.data?.salary_payments?.length ?? 0) === 0 ? (
            <p className="field-hint">No salary payments recorded for {payPeriod} yet.</p>
          ) : (
            <>
              <div className="ops-table-card ops-desktop-table-only">
                <div className="ops-table-wrap">
                  <table className="ops-table ops-table-compact">
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th>Employee</th>
                        {isOwner ? <th>Branch</th> : null}
                        <th>Method &amp; Ref</th>
                        <th>Status</th>
                        <th className="ops-cell-num">Amount</th>
                        {isOwner ? <th className="ops-cell-num">Actions</th> : null}
                      </tr>
                    </thead>
                    <tbody>
                      {salaryLedgerState.data!.salary_payments.map((sp) => {
                        const entryStatus = sp.entry_status ?? "recorded";
                        return (
                          <tr key={sp.id}>
                            <td>{sp.payment_date}</td>
                            <td>
                              <strong>{sp.staff_name}</strong>{" "}
                              <span className="ops-cell-secondary">({sp.job_role})</span>
                            </td>
                            {isOwner ? <td>{sp.branch_name}</td> : null}
                            <td>
                              <div>{sp.payment_method}</div>
                              {sp.payment_reference ? (
                                <div className="ops-cell-secondary ops-cell-mono">{sp.payment_reference}</div>
                              ) : null}
                            </td>
                            <td>
                              <span
                                className={`badge ${
                                  entryStatus === "recorded"
                                    ? "badge-success"
                                    : entryStatus === "corrected"
                                      ? "badge-warning"
                                      : "badge-danger"
                                }`}
                              >
                                {entryStatus === "recorded"
                                  ? "Recorded"
                                  : entryStatus === "corrected"
                                    ? "Corrected"
                                    : "Voided"}
                              </span>
                              {sp.void_reason ? (
                                <div className="ops-cell-secondary" style={{ maxWidth: "180px" }}>
                                  {sp.void_reason}
                                </div>
                              ) : null}
                            </td>
                            <td className="ops-cell-num">
                              <strong
                                style={{
                                  textDecoration: entryStatus === "recorded" ? "none" : "line-through",
                                  opacity: entryStatus === "recorded" ? 1 : 0.65,
                                }}
                              >
                                {formatInr(sp.amount)}
                              </strong>
                            </td>
                            {isOwner ? (
                              <td className="ops-cell-num">
                                {entryStatus === "recorded" ? (
                                  <ActionMenu
                                    label={`Audit actions for payment #${sp.id}`}
                                    items={[
                                      {
                                        id: "correct",
                                        label: "Correct Amount",
                                        icon: <RotateCcw size={14} />,
                                        onSelect: () => handleOpenCorrectModal(sp),
                                      },
                                      {
                                        id: "void",
                                        label: "Void Payment",
                                        icon: <Power size={14} />,
                                        danger: true,
                                        onSelect: () => handleOpenVoidModal(sp),
                                      },
                                    ]}
                                  />
                                ) : (
                                  <span className="ops-cell-secondary">Locked</span>
                                )}
                              </td>
                            ) : null}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="ops-mobile-list" role="list" aria-label="Salary payment history">
                {salaryLedgerState.data!.salary_payments.map((sp) => {
                  const entryStatus = sp.entry_status ?? "recorded";
                  return (
                    <article key={sp.id} className="ops-mobile-row-card" role="listitem">
                      <div className="ops-mobile-row-header">
                        <div>
                          <div className="ops-cell-primary">{sp.staff_name}</div>
                          <div className="ops-cell-secondary">
                            {sp.payment_date} · {sp.payment_method}
                          </div>
                        </div>
                        <strong>{formatInr(sp.amount)}</strong>
                      </div>
                      <div className="ops-inline-badges" style={{ justifyContent: "space-between" }}>
                        <span
                          className={`badge ${
                            entryStatus === "recorded"
                              ? "badge-success"
                              : entryStatus === "corrected"
                                ? "badge-warning"
                                : "badge-danger"
                          }`}
                        >
                          {entryStatus === "recorded"
                            ? "Recorded"
                            : entryStatus === "corrected"
                              ? "Corrected"
                              : "Voided"}
                        </span>
                        {isOwner && entryStatus === "recorded" ? (
                          <div className="ops-inline-badges">
                            <Button
                              variant="secondary"
                              size="sm"
                              onClick={() => handleOpenCorrectModal(sp)}
                            >
                              Correct
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              className="ops-btn-danger-outline"
                              onClick={() => handleOpenVoidModal(sp)}
                            >
                              Void
                            </Button>
                          </div>
                        ) : null}
                      </div>
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {/* Add / Edit Employee Modal */}
        {empModalOpen ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) setEmpModalOpen(false); }}>
            <div className="modal-dialog modal-dialog-lg" role="dialog" aria-modal="true" aria-labelledby="team-emp-modal-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Staff Profile</span>
                  <h2 id="team-emp-modal-title" style={{ fontSize: "1.3rem" }}>
                    {editingEmp ? `Edit ${editingEmp.full_name}` : "Add Property Staff Member"}
                  </h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setEmpModalOpen(false)} aria-label="Close">
                  &times;
                </button>
              </div>
              <form onSubmit={handleSaveEmployee} className="modal-body">
                {!editingEmp && isOwner ? (
                  <div className="field-group">
                    <label htmlFor="emp-branch" className="field-label">Branch</label>
                    <select id="emp-branch" className="select" value={empBranchId} onChange={(e) => setEmpBranchId(e.target.value)} required>
                      {(branchesState.data ?? []).map((b) => (
                        <option key={b.id} value={String(b.id)}>{b.name} ({b.code})</option>
                      ))}
                    </select>
                  </div>
                ) : null}
                <div className="booking-review-grid">
                  <div className="field-group">
                    <label htmlFor="emp-name" className="field-label">Full Name</label>
                    <input id="emp-name" className="input" value={empName} onChange={(e) => setEmpName(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-phone" className="field-label">Contact Phone</label>
                    <input id="emp-phone" className="input" value={empPhone} onChange={(e) => setEmpPhone(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-role" className="field-label">Job Role</label>
                    <select id="emp-role" className="select" value={empRole} onChange={(e) => setEmpRole(e.target.value)}>
                      {(metaState.data?.job_roles ?? [
                        "Front Desk",
                        "Housekeeping",
                        "Maintenance",
                        "Security",
                        "Kitchen & Stewarding",
                        "Duty Supervisor",
                        "Night Auditor",
                        "Other",
                      ]).map((r) => (
                        <option key={r} value={r}>{r}</option>
                      ))}
                    </select>
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-salary" className="field-label">Monthly Salary (INR)</label>
                    <input id="emp-salary" type="number" step="0.01" min="0" className="input" value={empSalary} onChange={(e) => setEmpSalary(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-joining" className="field-label">Joining Date</label>
                    <input id="emp-joining" type="date" className="input" value={empJoiningDate} onChange={(e) => setEmpJoiningDate(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-email" className="field-label">Email (Optional)</label>
                    <input id="emp-email" type="email" className="input" value={empEmail} onChange={(e) => setEmpEmail(e.target.value)} />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-ice-name" className="field-label">Emergency Contact Name</label>
                    <input id="emp-ice-name" className="input" value={empEmergencyName} onChange={(e) => setEmpEmergencyName(e.target.value)} />
                  </div>
                  <div className="field-group">
                    <label htmlFor="emp-ice-phone" className="field-label">Emergency Contact Phone</label>
                    <input id="emp-ice-phone" className="input" value={empEmergencyPhone} onChange={(e) => setEmpEmergencyPhone(e.target.value)} />
                  </div>
                </div>
                <div className="field-group">
                  <label htmlFor="emp-address" className="field-label">Residential Address</label>
                  <input id="emp-address" className="input" value={empAddress} onChange={(e) => setEmpAddress(e.target.value)} />
                </div>
                <div className="field-group">
                  <label htmlFor="emp-notes" className="field-label">Internal Notes</label>
                  <input id="emp-notes" className="input" value={empNotes} onChange={(e) => setEmpNotes(e.target.value)} />
                </div>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setEmpModalOpen(false)}>Cancel</Button>
                  <Button type="submit" variant="primary" disabled={savingEmp}>
                    {savingEmp ? "Saving..." : "Save Staff Record"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        ) : null}

        {/* Salary Payment Modal */}
        {salaryTarget ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) setSalaryTarget(null); }}>
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="sal-modal-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Payroll Disbursement</span>
                  <h2 id="sal-modal-title" style={{ fontSize: "1.3rem" }}>Pay {salaryTarget.full_name}</h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setSalaryTarget(null)} aria-label="Close">&times;</button>
              </div>
              <form onSubmit={handlePaySalary} className="modal-body">
                <div className="booking-review-grid">
                  <div className="booking-review-item">
                    <span className="field-label">Monthly Salary</span>
                    <strong>{formatInr(salaryTarget.monthly_salary)}</strong>
                  </div>
                  <div className="booking-review-item">
                    <span className="field-label">Outstanding ({payPeriod})</span>
                    <strong>{formatInr(salaryTarget.salary_outstanding)}</strong>
                  </div>
                </div>
                <div className="booking-review-grid">
                  <div className="field-group">
                    <label htmlFor="sal-amt" className="field-label">Amount (INR)</label>
                    <input id="sal-amt" type="number" step="0.01" min="0.01" className="input" value={salAmount} onChange={(e) => setSalAmount(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="sal-date" className="field-label">Payment Date</label>
                    <input id="sal-date" type="date" className="input" value={salDate} onChange={(e) => setSalDate(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="sal-method" className="field-label">Payment Method</label>
                    <select id="sal-method" className="select" value={salMethod} onChange={(e) => setSalMethod(e.target.value)}>
                      {(metaState.data?.payment_methods ?? ["Cash", "UPI", "Bank Transfer", "Card", "Cheque"]).map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                  </div>
                  <div className="field-group">
                    <label htmlFor="sal-ref" className="field-label">Reference (Optional)</label>
                    <input id="sal-ref" className="input" value={salRef} onChange={(e) => setSalRef(e.target.value)} />
                  </div>
                </div>
                <div className="field-group">
                  <label htmlFor="sal-notes" className="field-label">Notes</label>
                  <input id="sal-notes" className="input" value={salNotes} onChange={(e) => setSalNotes(e.target.value)} />
                </div>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setSalaryTarget(null)}>Cancel</Button>
                  <Button type="submit" variant="primary" disabled={savingSalary}>
                    {savingSalary ? "Recording..." : "Record Salary Payment"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        ) : null}

        {/* Staff Deactivate / Terminate / Reactivate Modal */}
        {statusTarget ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !savingStatus) setStatusTarget(null); }}>
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="staff-status-modal-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Workforce Lifecycle</span>
                  <h2 id="staff-status-modal-title" style={{ fontSize: "1.3rem" }}>
                    Update Status: {statusTarget.full_name}
                  </h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setStatusTarget(null)} disabled={savingStatus} aria-label="Close">&times;</button>
              </div>
              <form onSubmit={handleSaveEmployeeStatus} className="modal-body">
                <div className="avail-banner avail-banner-warning" role="note">
                  <span>
                    Deactivating or terminating staff is non-destructive. Historical attendance and payroll records remain permanently preserved for audits.
                  </span>
                </div>
                <div className="field-group">
                  <label htmlFor="staff-next-status" className="field-label">Target Employment Status</label>
                  <select
                    id="staff-next-status"
                    className="select"
                    value={statusNextState}
                    onChange={(e) => setStatusNextState(e.target.value as "active" | "inactive" | "terminated")}
                  >
                    {statusTarget.employment_status === "active" ? (
                      <>
                        <option value="inactive">Deactivate Staff (Leave / Hold)</option>
                        <option value="terminated">Terminate Staff (Separated)</option>
                      </>
                    ) : (
                      <>
                        <option value="active">Reactivate Staff</option>
                        {statusTarget.employment_status === "inactive" ? (
                          <option value="terminated">Terminate Staff (Separated)</option>
                        ) : null}
                      </>
                    )}
                  </select>
                </div>
                {statusNextState === "terminated" ? (
                  <div className="field-group">
                    <label htmlFor="staff-term-date" className="field-label">Termination Date</label>
                    <input
                      id="staff-term-date"
                      type="date"
                      className="input"
                      value={statusTermDate}
                      onChange={(e) => setStatusTermDate(e.target.value)}
                      required
                    />
                  </div>
                ) : null}
                <div className="field-group">
                  <label htmlFor="staff-status-reason" className="field-label">
                    Reason {statusNextState === "active" ? "(Optional)" : "(Required)"}
                  </label>
                  <textarea
                    id="staff-status-reason"
                    className="textarea"
                    rows={3}
                    placeholder="Document reason for audit history..."
                    value={statusReason}
                    onChange={(e) => setStatusReason(e.target.value)}
                    required={statusNextState !== "active"}
                  />
                </div>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setStatusTarget(null)} disabled={savingStatus}>Cancel</Button>
                  <Button
                    type="submit"
                    variant={statusNextState === "active" ? "primary" : "secondary"}
                    className={statusNextState === "terminated" ? "ops-btn-danger" : ""}
                    disabled={savingStatus}
                  >
                    {savingStatus
                      ? "Updating..."
                      : statusNextState === "terminated"
                        ? "Confirm Termination"
                        : statusNextState === "inactive"
                          ? "Confirm Deactivation"
                          : "Confirm Reactivation"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        ) : null}

        {/* Employee Details & History Modal */}
        {detailTargetId !== null ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) setDetailTargetId(null); }}>
            <div className="modal-dialog modal-dialog-lg" role="dialog" aria-modal="true" aria-labelledby="emp-detail-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Staff Profile &amp; Audit History</span>
                  <h2 id="emp-detail-title" style={{ fontSize: "1.3rem" }}>
                    {employeeDetailState.data?.employee.full_name ?? "Employee Details"}
                  </h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setDetailTargetId(null)} aria-label="Close">&times;</button>
              </div>
              <div className="modal-body" style={{ display: "grid", gap: "var(--space-3)" }}>
                {employeeDetailState.loading ? (
                  <LoadingState label="Loading staff profile and payroll history..." />
                ) : employeeDetailState.error ? (
                  <ErrorState title="Could not load details" message={employeeDetailState.error} onRetry={employeeDetailState.reload} />
                ) : employeeDetailState.data ? (
                  <>
                    <div className="booking-review-grid">
                      <div className="booking-review-item">
                        <span className="field-label">Role &amp; Branch</span>
                        <div><strong>{employeeDetailState.data.employee.job_role}</strong></div>
                        <div className="ops-cell-secondary">{employeeDetailState.data.employee.branch?.name ?? `Branch #${employeeDetailState.data.employee.branch_id}`}</div>
                      </div>
                      <div className="booking-review-item">
                        <span className="field-label">Employment Status</span>
                        <div><strong>{employeeDetailState.data.employee.employment_status.toUpperCase()}</strong></div>
                        {employeeDetailState.data.employee.termination_date ? (
                          <div className="ops-cell-secondary">Terminated: {employeeDetailState.data.employee.termination_date}</div>
                        ) : null}
                        {employeeDetailState.data.employee.status_reason ? (
                          <div className="ops-cell-secondary">{employeeDetailState.data.employee.status_reason}</div>
                        ) : null}
                      </div>
                      <div className="booking-review-item">
                        <span className="field-label">Current Month Salary ({employeeDetailState.data.pay_period})</span>
                        <div>Base: <strong>{formatInr(employeeDetailState.data.employee.monthly_salary)}</strong></div>
                        <div className="ops-cell-secondary">Paid: {formatInr(employeeDetailState.data.employee.paid_in_period)} · Due: {formatInr(employeeDetailState.data.employee.salary_outstanding)}</div>
                      </div>
                    </div>
                    {isOwner ? (
                      <div className="booking-review-item">
                        <span className="field-label">Operational Permissions (Owner)</span>
                        <div className="ops-inline-badges" style={{ gap: "6px", marginTop: "6px" }}>
                          {(
                            [
                              ["can_manage_front_desk", "Desk"],
                              ["can_manage_housekeeping", "Housekeeping"],
                              ["can_manage_maintenance", "Maintenance"],
                              ["can_handle_cash", "Cash"],
                            ] as const
                          ).map(([permKey, label]) => (
                            <Button
                              key={permKey}
                              variant={employeeDetailState.data!.employee.permissions[permKey] ? "primary" : "ghost"}
                              size="sm"
                              disabled={busyId === employeeDetailState.data!.employee.id}
                              onClick={() => void handleTogglePermission(employeeDetailState.data!.employee, permKey)}
                            >
                              <ShieldCheck size={12} aria-hidden="true" />
                              {label}
                            </Button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    <div className="booking-review-item">
                      <span className="field-label">Salary Ledger ({employeeDetailState.data.salary_payments.length} entries)</span>
                      {employeeDetailState.data.salary_payments.length === 0 ? (
                        <p className="ops-cell-secondary" style={{ marginTop: "6px" }}>No disbursements recorded yet.</p>
                      ) : (
                        <div className="table-scroll" style={{ marginTop: "8px" }}>
                          <table className="data-table">
                            <thead>
                              <tr><th>Date</th><th>Period</th><th>Method</th><th>Status</th><th>Amount</th></tr>
                            </thead>
                            <tbody>
                              {employeeDetailState.data.salary_payments.map((sp) => (
                                <tr key={sp.id}>
                                  <td>{sp.payment_date}</td>
                                  <td>{sp.pay_period}</td>
                                  <td>{sp.payment_method}</td>
                                  <td>{sp.entry_status ?? "recorded"}</td>
                                  <td>{formatInr(sp.amount)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  </>
                ) : null}
                <div className="modal-footer">
                  <Button variant="secondary" onClick={() => setDetailTargetId(null)}>Close</Button>
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {/* Owner Void Salary Payment Modal */}
        {voidTarget ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !savingVoid) setVoidTarget(null); }}>
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="void-pay-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Owner Payroll Audit</span>
                  <h2 id="void-pay-title" style={{ fontSize: "1.3rem" }}>Void Salary Payment #{voidTarget.id}</h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setVoidTarget(null)} disabled={savingVoid} aria-label="Close">&times;</button>
              </div>
              <form onSubmit={handleConfirmVoidPayment} className="modal-body">
                <div className="avail-banner avail-banner-error" role="note">
                  <span>
                    Voiding marks this {formatInr(voidTarget.amount)} disbursement for {voidTarget.staff_name} ({voidTarget.pay_period}) as voided without deleting the historical record, and immediately recalculates salary balance due.
                  </span>
                </div>
                <div className="field-group">
                  <label htmlFor="void-pay-reason" className="field-label">Mandatory Void Reason</label>
                  <textarea
                    id="void-pay-reason"
                    className="textarea"
                    rows={3}
                    placeholder="Example: Bank transfer reversed or duplicate entry..."
                    value={voidReason}
                    onChange={(e) => setVoidReason(e.target.value)}
                    required
                  />
                </div>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setVoidTarget(null)} disabled={savingVoid}>Cancel</Button>
                  <Button type="submit" variant="secondary" className="ops-btn-danger" disabled={savingVoid}>
                    {savingVoid ? "Voiding..." : "Confirm Void Payment"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        ) : null}

        {/* Owner Correct Salary Payment Modal */}
        {correctTarget ? (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !savingCorrection) setCorrectTarget(null); }}>
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="corr-pay-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Owner Payroll Correction</span>
                  <h2 id="corr-pay-title" style={{ fontSize: "1.3rem" }}>Correct Salary Payment #{correctTarget.id}</h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setCorrectTarget(null)} disabled={savingCorrection} aria-label="Close">&times;</button>
              </div>
              <form onSubmit={handleConfirmCorrectPayment} className="modal-body">
                <div className="avail-banner avail-banner-warning" role="note">
                  <span>
                    The original {formatInr(correctTarget.amount)} entry will be marked Corrected and linked in the audit trail to the new replacement entry below.
                  </span>
                </div>
                <div className="booking-review-grid">
                  <div className="field-group">
                    <label htmlFor="corr-amt" className="field-label">Corrected Amount (INR)</label>
                    <input id="corr-amt" type="number" step="0.01" min="0.01" className="input" value={corrAmount} onChange={(e) => setCorrAmount(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="corr-date" className="field-label">Payment Date</label>
                    <input id="corr-date" type="date" className="input" value={corrDate} onChange={(e) => setCorrDate(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="corr-period" className="field-label">Pay Period (YYYY-MM)</label>
                    <input id="corr-period" type="month" className="input" value={corrPeriod} onChange={(e) => setCorrPeriod(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label htmlFor="corr-method" className="field-label">Method</label>
                    <select id="corr-method" className="select" value={corrMethod} onChange={(e) => setCorrMethod(e.target.value)}>
                      {(metaState.data?.payment_methods ?? ["Cash", "UPI", "Bank Transfer", "Card", "Cheque"]).map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="field-group">
                  <label htmlFor="corr-ref" className="field-label">Payment Reference</label>
                  <input id="corr-ref" className="input" value={corrRef} onChange={(e) => setCorrRef(e.target.value)} />
                </div>
                <div className="field-group">
                  <label htmlFor="corr-reason" className="field-label">Mandatory Correction Reason</label>
                  <textarea id="corr-reason" className="textarea" rows={2} placeholder="Explain what changed..." value={corrReason} onChange={(e) => setCorrReason(e.target.value)} required />
                </div>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setCorrectTarget(null)} disabled={savingCorrection}>Cancel</Button>
                  <Button type="submit" variant="primary" disabled={savingCorrection}>
                    {savingCorrection ? "Saving Correction..." : "Save Corrected Payment"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
        ) : null}
      </div>
    </section>
  );
}

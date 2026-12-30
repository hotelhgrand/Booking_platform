import { Building2, Layers, RotateCcw } from "lucide-react";
import { useMemo } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { Button } from "../components/common/Button";
import { CategoryCard } from "../components/common/CategoryCard";
import { EmptyState, ErrorState, LoadingState } from "../components/common/StateFeedback";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchPublicBranches, fetchPublicCategories } from "../services/publicApi";
import type { AcFilterValue, PublicBranch } from "../types/api";

export function CategoriesPage() {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const preloadedBranches =
    (location.state as { preloadedBranches?: PublicBranch[] } | null)?.preloadedBranches ?? null;

  const branchParam = searchParams.get("branch_id") ?? "";
  const categoryParam = searchParams.get("category_id") ?? "";
  const acParam = (searchParams.get("ac") ?? "all") as AcFilterValue;

  const branchId = /^\d+$/.test(branchParam) ? Number(branchParam) : undefined;
  const categoryId = /^\d+$/.test(categoryParam) ? Number(categoryParam) : undefined;
  const acFilter: AcFilterValue =
    acParam === "ac" || acParam === "non_ac" ? acParam : "all";
  const isAcQuery = acFilter === "ac" ? true : acFilter === "non_ac" ? false : undefined;

  const {
    data: branches,
    loading: branchesLoading,
    error: branchesError,
  } = useAsyncData((signal) => fetchPublicBranches(signal), [], {
    initialData: preloadedBranches,
  });

  const {
    data: categoriesResponse,
    loading: categoriesLoading,
    error: categoriesError,
    reload: reloadCategories,
  } = useAsyncData(
    (signal) =>
      fetchPublicCategories(
        {
          branch_id: branchId,
        },
        signal
      ),
    [branchId]
  );

  const uniqueCategoryFilterItems = useMemo(() => {
    if (!categoriesResponse?.categories) {
      return [];
    }
    const map = new Map<number, string>();
    for (const opt of categoriesResponse.categories) {
      if (!map.has(opt.category_id)) {
        const label =
          !branchId && opt.branch?.name ? `${opt.name} (${opt.branch.name})` : opt.name;
        map.set(opt.category_id, label);
      }
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [categoriesResponse, branchId]);

  const options = useMemo(() => {
    const rawOptions = categoriesResponse?.categories ?? [];
    return rawOptions.filter((opt) => {
      if (categoryId !== undefined && opt.category_id !== categoryId) {
        return false;
      }
      if (isAcQuery !== undefined && opt.is_ac !== isAcQuery) {
        return false;
      }
      return true;
    });
  }, [categoriesResponse, categoryId, isAcQuery]);

  const updateParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (!value || value === "all") {
      next.delete(key);
    } else {
      next.set(key, value);
    }
    if (key === "branch_id") {
      next.delete("category_id");
    }
    setSearchParams(next);
  };

  const resetFilters = () => {
    setSearchParams(new URLSearchParams());
  };

  const selectedBranch = branches?.find((b) => b.id === branchId) ?? null;
  const totalCount = options.length;

  return (
    <>
      <section className="page-hero-band" style={{ padding: "20px 0" }}>
        <div className="container">
          <div className="section-header" style={{ marginBottom: 0 }}>
            <span className="eyebrow" style={{ color: "var(--color-accent-on-dark)" }}>
              Room Categories
            </span>
            <h1 style={{ fontSize: "clamp(1.5rem, 2.6vw, 2rem)" }}>
              {selectedBranch ? `Room Categories · ${selectedBranch.name}` : "Explore Room Categories"}
            </h1>
            <p style={{ fontSize: "0.92rem" }}>
              Filter by branch, category, or AC preference, compare duration packages, and click
              Book Now to select your check-in date and time.
            </p>
          </div>
        </div>
      </section>

      <section className="section" style={{ paddingTop: "20px" }}>
        <div className="container">
          <nav className="booking-stepper" aria-label="Booking journey steps">
            <span className="booking-step-pill booking-step-active">1. Branch &amp; Category</span>
            <span className="booking-step-pill">2. Date, Time &amp; Duration</span>
            <span className="booking-step-pill">3. Guest Details &amp; Review</span>
            <span className="booking-step-pill">4. Payment &amp; Receipt</span>
          </nav>

          <div className="filters-panel" role="search" aria-label="Filter room categories">
            <div className="filters-grid">
              <div className="field-group">
                <label htmlFor="filter-branch" className="field-label">
                  Branch
                </label>
                <select
                  id="filter-branch"
                  className="select"
                  value={branchId ? String(branchId) : ""}
                  onChange={(e) => updateParam("branch_id", e.target.value)}
                  disabled={branchesLoading}
                >
                  <option value="">All active branches</option>
                  {branches?.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name} ({b.city})
                    </option>
                  ))}
                </select>
              </div>

              <div className="field-group">
                <label htmlFor="filter-category" className="field-label">
                  Category
                </label>
                <select
                  id="filter-category"
                  className="select"
                  value={categoryId ? String(categoryId) : ""}
                  onChange={(e) => updateParam("category_id", e.target.value)}
                >
                  <option value="">All categories</option>
                  {uniqueCategoryFilterItems.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field-group">
                <label htmlFor="filter-ac" className="field-label">
                  Air Conditioning
                </label>
                <select
                  id="filter-ac"
                  className="select"
                  value={acFilter}
                  onChange={(e) => updateParam("ac", e.target.value)}
                >
                  <option value="all">AC &amp; Non-AC</option>
                  <option value="ac">AC only</option>
                  <option value="non_ac">Non-AC only</option>
                </select>
              </div>

              <div className="filters-actions">
                <Button
                  variant="secondary"
                  onClick={resetFilters}
                  disabled={!branchId && !categoryId && acFilter === "all"}
                >
                  <RotateCcw size={15} aria-hidden="true" />
                  Reset
                </Button>
              </div>
            </div>

            {branchesError ? (
              <p className="rate-subtext" style={{ color: "var(--color-danger)", marginTop: "10px" }}>
                Could not load branch filter options: {branchesError}
              </p>
            ) : null}
          </div>

          {!categoriesLoading && !categoriesError ? (
            <div className="results-toolbar">
              <div className="results-count" aria-live="polite">
                <Layers size={16} aria-hidden="true" />
                <span>
                  {totalCount} category {totalCount === 1 ? "option" : "options"}
                  {selectedBranch ? ` at ${selectedBranch.name}` : ""}
                </span>
              </div>
              {selectedBranch ? (
                <span className="badge badge-navy">
                  <Building2 size={13} aria-hidden="true" />
                  {selectedBranch.code}
                </span>
              ) : null}
            </div>
          ) : null}

          {categoriesLoading ? <LoadingState label="Loading room categories..." /> : null}

          {!categoriesLoading && categoriesError ? (
            <ErrorState
              title="Could not load room categories"
              message={categoriesError}
              onRetry={reloadCategories}
            />
          ) : null}

          {!categoriesLoading && !categoriesError && options.length === 0 ? (
            <EmptyState
              icon={<Layers size={24} />}
              title="No room categories matched your filters"
              message={
                branchId || categoryId || acFilter !== "all"
                  ? "Try resetting your filters or selecting another branch."
                  : "Room categories will appear here once configured by hotel management."
              }
              action={
                branchId || categoryId || acFilter !== "all" ? (
                  <Button variant="secondary" onClick={resetFilters}>
                    Clear filters
                  </Button>
                ) : undefined
              }
            />
          ) : null}

          {!categoriesLoading && !categoriesError && options.length > 0 ? (
            <div className="grid category-cards-grid">
              {options.map((opt) => (
                <CategoryCard
                  key={opt.option_key}
                  option={opt}
                  categoryOptions={options.filter((o) => o.category_id === opt.category_id)}
                  preloadedBranch={branches?.find((b) => b.id === opt.branch_id) ?? null}
                  backTo={`${location.pathname}${location.search}`}
                />
              ))}
            </div>
          ) : null}
        </div>
      </section>
    </>
  );
}

import { MoreVertical } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

export interface ActionMenuItem {
  id: string;
  label: string;
  icon?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  onSelect: () => void;
}

export interface ActionMenuProps {
  label: string;
  items: readonly ActionMenuItem[];
  disabled?: boolean;
  align?: "left" | "right";
}

/**
 * Accessible compact 3-dot action menu for dense table rows and mobile cards.
 * Keeps menu items in the DOM (with `hidden` when closed) so screen readers and
 * SSR snapshots preserve action discovery without cluttering rows visually.
 */
export function ActionMenu({
  label,
  items,
  disabled = false,
  align = "right",
}: ActionMenuProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open || typeof document === "undefined") {
      return;
    }
    const handlePointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  if (items.length === 0) {
    return null;
  }

  return (
    <div className="action-menu" ref={rootRef}>
      <button
        type="button"
        className="icon-btn action-menu-trigger"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        disabled={disabled}
        onClick={() => setOpen((prev) => !prev)}
      >
        <MoreVertical size={16} aria-hidden="true" />
      </button>

      <div
        id={menuId}
        role="menu"
        hidden={!open}
        className={`action-menu-popover${align === "left" ? " action-menu-popover-left" : ""}`}
      >
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            role="menuitem"
            disabled={disabled || item.disabled}
            className={`action-menu-item${item.danger ? " action-menu-item-danger" : ""}`}
            onClick={() => {
              setOpen(false);
              item.onSelect();
            }}
          >
            {item.icon ? (
              <span className="action-menu-icon" aria-hidden="true">
                {item.icon}
              </span>
            ) : null}
            <span>{item.label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

import { useId, useState } from "react";
import type { ReactNode } from "react";
import { Minus, Plus } from "lucide-react";

export function DetailSection({ title, children, className, initiallyOpen = false, open, onOpenChange }: {
  title: ReactNode;
  children: ReactNode;
  className?: string;
  initiallyOpen?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const id = useId();
  const [local, setLocal] = useState(initiallyOpen);
  const expanded = open ?? local;

  return <section className={`detail-section ${className ?? ""}`}>
    <button type="button" className="detail-toggle" aria-expanded={expanded} aria-controls={id} onClick={() => {
      setLocal(!expanded);
      onOpenChange?.(!expanded);
    }}>
      <span>{title}</span>{expanded ? <Minus size={16} aria-hidden="true" /> : <Plus size={16} aria-hidden="true" />}
    </button>
    <div id={id} hidden={!expanded}>{children}</div>
  </section>;
}

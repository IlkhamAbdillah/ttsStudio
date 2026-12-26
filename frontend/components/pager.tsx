import { Button } from "@/components/ui/button";

export function Pager({ total, offset, size, onChange }: { total: number; offset: number; size: number; onChange: (offset: number) => void }) {
  if (total <= size) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex items-center justify-between text-sm text-muted-foreground">
      <span>
        {offset + 1} to {Math.min(offset + size, total)} of {total}
      </span>
      <div className="flex gap-2">
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - size))}>
          Previous
        </Button>
        <Button size="sm" variant="outline" disabled={offset + size >= total} onClick={() => onChange(offset + size)}>
          Next
        </Button>
      </div>
    </nav>
  );
}

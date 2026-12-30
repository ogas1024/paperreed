import * as React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/shared/lib/utils";

export interface SelectProps
  extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "size"> {
  uiSize?: "sm" | "md";
  variant?: "default" | "ghost";
}

export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, uiSize = "md", variant = "default", children, ...props }, ref) => (
    <div className="relative inline-flex items-center">
      <select
        ref={ref}
        className={cn(
          "cursor-pointer appearance-none rounded-md font-normal text-foreground transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-50",
          uiSize === "sm" ? "h-7 pl-2 pr-6 text-[12px]" : "h-8 pl-2.5 pr-7 text-[13px]",
          variant === "default"
            ? "border border-border bg-card hover:border-border-strong hover:bg-surface/60 focus-visible:border-primary"
            : "border border-transparent bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground",
          className,
        )}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        className={cn(
          "pointer-events-none absolute text-subtle-foreground",
          uiSize === "sm" ? "right-1.5 size-3" : "right-2 size-3.5",
        )}
        strokeWidth={1.75}
      />
    </div>
  ),
);
Select.displayName = "Select";

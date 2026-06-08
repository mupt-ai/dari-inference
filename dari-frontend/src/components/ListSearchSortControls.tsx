import { ChevronDown, Search } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";

export type ListSortOption<Value extends string> = {
  value: Value;
  label: string;
};

type ListSearchSortControlsProps<SortValue extends string> = {
  searchValue: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder: string;
  searchAriaLabel: string;
  sortValue: SortValue;
  onSortChange: (value: SortValue) => void;
  sortOptions: readonly ListSortOption<SortValue>[];
  sortAriaLabel: string;
  sortLabel?: string;
};

export function ListSearchSortControls<SortValue extends string>({
  searchValue,
  onSearchChange,
  searchPlaceholder,
  searchAriaLabel,
  sortValue,
  onSortChange,
  sortOptions,
  sortAriaLabel,
  sortLabel = "Sort",
}: ListSearchSortControlsProps<SortValue>) {
  const selectedSortLabel =
    sortOptions.find((option) => option.value === sortValue)?.label ??
    sortLabel;

  const handleSortChange = (value: string) => {
    const option = sortOptions.find((candidate) => candidate.value === value);
    if (option) onSortChange(option.value);
  };

  return (
    <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="relative sm:max-w-sm sm:flex-1">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          value={searchValue}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder={searchPlaceholder}
          aria-label={searchAriaLabel}
          className="pl-9"
        />
      </div>
      <div className="flex items-center gap-2">
        <span className="text-sm text-muted-foreground">{sortLabel}</span>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="outline"
              aria-label={sortAriaLabel}
              className="min-w-[160px] justify-between gap-2"
            >
              <span>{selectedSortLabel}</span>
              <ChevronDown className="h-4 w-4 opacity-50" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuRadioGroup
              value={sortValue}
              onValueChange={handleSortChange}
            >
              {sortOptions.map((option) => (
                <DropdownMenuRadioItem key={option.value} value={option.value}>
                  {option.label}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  );
}

type NoSearchResultsProps = {
  title: string;
  description: string;
  onClear: () => void;
  clearLabel?: string;
};

export function NoSearchResults({
  title,
  description,
  onClear,
  clearLabel = "Clear Search",
}: NoSearchResultsProps) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <Button type="button" variant="outline" onClick={onClear}>
          {clearLabel}
        </Button>
      </CardContent>
    </Card>
  );
}

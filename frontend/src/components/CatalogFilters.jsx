import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";

const ALL = "__all__";

const FilterSelect = ({ testId, label, value, options, onChange }) => (
  <Select value={value || ALL} onValueChange={(v) => onChange(v === ALL ? "" : v)}>
    <SelectTrigger data-testid={testId} className="w-[240px] bg-white"><SelectValue placeholder={label} /></SelectTrigger>
    <SelectContent>
      <SelectItem value={ALL}>{label}: tutte</SelectItem>
      {options.map(([name, count]) => <SelectItem key={name} value={name}>{name} ({count})</SelectItem>)}
    </SelectContent>
  </Select>
);

const countBy = (items, key) => {
  const m = new Map();
  items.forEach((p) => { if (p[key]) m.set(p[key], (m.get(p[key]) || 0) + 1); });
  return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]));
};

export const CatalogFilters = ({ products, filters, onChange }) => (
  <div data-testid="catalog-filters" className="flex flex-wrap items-center gap-3">
    <FilterSelect testId="filter-category" label="Categoria" value={filters.category} options={countBy(products, "category")} onChange={(v) => onChange({ ...filters, category: v })} />
    <FilterSelect testId="filter-brand" label="Marca" value={filters.brand} options={countBy(products, "brand")} onChange={(v) => onChange({ ...filters, brand: v })} />
    <div className="flex items-center gap-2">
      <Checkbox id="only-available" data-testid="filter-available" checked={filters.available} onCheckedChange={(v) => onChange({ ...filters, available: !!v })} />
      <Label htmlFor="only-available" className="text-sm cursor-pointer">Solo disponibili</Label>
    </div>
  </div>
);

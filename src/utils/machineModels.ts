import type { MachineModel } from '../types';

export const CANONICAL_MACHINE_MODELS: readonly MachineModel[] = [
  { id: 'F25', model_code: 'F25', display_name: 'Foodie F25', capacity: '25 kg/day', is_active: true },
  { id: 'F100', model_code: 'F100', display_name: 'Foodie F100', capacity: '100 kg/day', is_active: true },
  { id: 'F500', model_code: 'F500', display_name: 'Foodie F500', capacity: '500 kg/day', is_active: true },
  { id: 'F1000', model_code: 'F1000', display_name: 'Foodie F1000', capacity: '1000 kg/day', is_active: true },
];

const MODEL_ORDER = ['F25', 'F100', 'F500', 'F1000'];

export function sortMachineModels(models: MachineModel[]): MachineModel[] {
  return [...models].sort((a, b) => {
    const idxA = MODEL_ORDER.indexOf(a.model_code);
    const idxB = MODEL_ORDER.indexOf(b.model_code);
    if (idxA !== -1 && idxB !== -1) return idxA - idxB;
    return a.model_code.localeCompare(b.model_code);
  });
}

export function resolveModelCapacity(modelValue: string, models: MachineModel[]): string {
  const normalized = modelValue.trim().toUpperCase();
  if (!normalized) return '';

  const matchInList = (list: readonly MachineModel[]) =>
    list.find(
      (m) =>
        m.model_code.toUpperCase() === normalized ||
        m.display_name.toUpperCase() === normalized
    );

  const matched = matchInList(models) ?? matchInList(CANONICAL_MACHINE_MODELS);
  return matched?.capacity ?? '';
}

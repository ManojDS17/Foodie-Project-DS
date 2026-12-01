import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth, useSilentRefresh } from '../../hooks';
import { machinesApi, orgsApi } from '../../services/api';
import { getSavedRowsPerPage } from '../common/pagination';
import { getCachedValue, invalidateCachedValue, setCachedValue } from '../../utils/clientCache';
import type { Machine, Organization } from '../../types';

const fetchMachinesPageBundle = async (isOem: boolean, signal?: AbortSignal) => {
  const [machineList, orgList] = await Promise.all([
    machinesApi.getAll(undefined, signal),
    isOem ? orgsApi.getAll(undefined, signal) : Promise.resolve([]),
  ]);
  return { machineList, orgList };
};

export interface UseMachinesListOptions {
  isOem: boolean;
  pauseRefresh?: boolean;
  onToast: (toast: { message: string; type?: 'success' | 'error' | 'info' }) => void;
}

export function useMachinesList({ isOem, pauseRefresh = false, onToast }: UseMachinesListOptions) {
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlSearchQuery = searchParams.get('search') || searchParams.get('q') || '';
  const targetMachineParam = searchParams.get('select') || searchParams.get('serial');

  const cacheKey = `machines-list:${user?.id || ''}:${user?.organization_id || ''}:${isOem}`;
  const initialCached = user?.id
    ? getCachedValue<{ machineList: Machine[]; orgList: Organization[] }>(cacheKey)
    : undefined;

  const [machines, setMachines] = useState<Machine[]>(() => initialCached?.machineList ?? []);
  const [organizations, setOrganizations] = useState<Organization[]>(() => initialCached?.orgList ?? []);
  const [isLoading, setIsLoading] = useState<boolean>(() => !initialCached);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [prevUrlSearch, setPrevUrlSearch] = useState(urlSearchQuery);
  const [searchQuery, setSearchQuery] = useState(() => urlSearchQuery);
  const [statusFilter, setStatusFilter] = useState<string>('All');
  const [clientFilter, setClientFilter] = useState<string>('All clients');
  const [locationFilter, setLocationFilter] = useState<string>('All locations');
  const [showMoreFilters, setShowMoreFilters] = useState<boolean>(false);
  const [modelFilter, setModelFilter] = useState<string>('All');

  const [currentPage, setCurrentPage] = useState<number>(1);
  const [rowsPerPage, setRowsPerPage] = useState<number>(() => getSavedRowsPerPage());

  const [selectedMachine, setSelectedMachine] = useState<Machine | null>(null);
  const [prevTargetMachineParam, setPrevTargetMachineParam] = useState<string | null>(
    targetMachineParam
  );
  const [isDeleting, setIsDeleting] = useState(false);
  const hasLoadedRef = useRef(Boolean(initialCached));
  const fetchGenRef = useRef(0);
  const [prevCacheKey, setPrevCacheKey] = useState(cacheKey);

  if (cacheKey !== prevCacheKey) {
    setPrevCacheKey(cacheKey);
    const nextCached = user?.id
      ? getCachedValue<{ machineList: Machine[]; orgList: Organization[] }>(cacheKey)
      : undefined;
    setMachines(nextCached?.machineList ?? []);
    setOrganizations(nextCached?.orgList ?? []);
    setIsLoading(!nextCached);
    setLoadError(null);
  }

  const fetchData = useCallback(
    async (showSpinner = false, signal?: AbortSignal, silent = false): Promise<boolean> => {
      const reqGen = ++fetchGenRef.current;
      if (showSpinner) setIsLoading(true);
      try {
        const bundle = await fetchMachinesPageBundle(isOem, signal);
        if (signal?.aborted || reqGen !== fetchGenRef.current) return false;
        hasLoadedRef.current = true;
        setCachedValue(cacheKey, bundle);
        setMachines(bundle.machineList);
        setOrganizations(bundle.orgList);
        setLoadError(null);
        return true;
      } catch (err: any) {
        if (err?.name === 'AbortError' || signal?.aborted || reqGen !== fetchGenRef.current) return false;
        console.error('Failed to load fleet machines data:', err);
        if (!silent || !hasLoadedRef.current) {
          setLoadError(err?.message || 'Unable to load fleet machines. Please try again.');
        }
        return false;
      } finally {
        if (!signal?.aborted && reqGen === fetchGenRef.current) setIsLoading(false);
      }
    },
    [cacheKey, isOem]
  );

  useEffect(() => {
    hasLoadedRef.current = Boolean(
      user?.id && getCachedValue<{ machineList: Machine[]; orgList: Organization[] }>(cacheKey)
    );
    const reqGen = ++fetchGenRef.current;
    const controller = new AbortController();
    fetchMachinesPageBundle(isOem, controller.signal)
      .then((bundle) => {
        if (controller.signal.aborted || reqGen !== fetchGenRef.current) return;
        hasLoadedRef.current = true;
        setCachedValue(cacheKey, bundle);
        setMachines(bundle.machineList);
        setOrganizations(bundle.orgList);
        setLoadError(null);
      })
      .catch((err: any) => {
        if (err?.name === 'AbortError' || controller.signal.aborted || reqGen !== fetchGenRef.current) return;
        console.error('Failed to load fleet machines data:', err);
        if (!hasLoadedRef.current) {
          setLoadError(err?.message || 'Unable to load fleet machines. Please try again.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted && reqGen === fetchGenRef.current) setIsLoading(false);
      });
    return () => controller.abort();
  }, [cacheKey, isOem, user?.id]);

  useSilentRefresh((signal) => fetchData(false, signal, true), {
    intervalMs: 10000,
    enabled: !isLoading && !pauseRefresh && !selectedMachine,
  });

  if (urlSearchQuery !== prevUrlSearch) {
    setPrevUrlSearch(urlSearchQuery);
    if (urlSearchQuery) {
      setSearchQuery(urlSearchQuery);
    }
  }

  if (targetMachineParam !== prevTargetMachineParam) {
    setPrevTargetMachineParam(targetMachineParam);
    if (!targetMachineParam) {
      setSelectedMachine(null);
    } else {
      const cached = machines.find(
        (m) =>
          m.id === targetMachineParam ||
          (m.serial_number &&
            m.serial_number.toLowerCase() === targetMachineParam.toLowerCase()) ||
          (m.machine_code &&
            m.machine_code.toLowerCase() === targetMachineParam.toLowerCase())
      );
      if (cached) setSelectedMachine(cached);
    }
  }

  useEffect(() => {
    if (!targetMachineParam) return;
    let isActive = true;

    machinesApi
      .getById(targetMachineParam)
      .then((verified) => {
        if (!isActive) return;
        setSelectedMachine(verified);
        setMachines((prev) => prev.map((m) => (m.id === verified.id ? verified : m)));
      })
      .catch((err: any) => {
        if (!isActive) return;
        setSelectedMachine(null);
        setSearchParams((prev) => {
          const next = new URLSearchParams(prev);
          next.delete('select');
          next.delete('serial');
          return next;
        });
        onToast({
          message: err?.message || 'Access denied: Machine not found or unauthorized.',
          type: 'error',
        });
      });

    return () => {
      isActive = false;
    };
  }, [targetMachineParam, setSearchParams, onToast]);

  const handleSelectMachine = useCallback(
    (machine: Machine) => {
      setSelectedMachine(machine);
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev);
        next.set('select', machine.id);
        return next;
      });
    },
    [setSearchParams]
  );

  const totalCount = machines.length;
  const runningCount = machines.filter(
    (m) => (m.operational_status || '').toLowerCase() === 'running'
  ).length;
  const idleCount = machines.filter(
    (m) => (m.operational_status || '').toLowerCase() === 'idle'
  ).length;
  const maintenanceCount = machines.filter(
    (m) => (m.operational_status || '').toLowerCase() === 'maintenance'
  ).length;

  const uniqueLocations = useMemo(() => {
    const locSet = new Set<string>();
    machines.forEach((m) => {
      if (m.organization_id) {
        if (m.lease_location_label?.trim()) locSet.add(m.lease_location_label.trim());
      } else if (isOem && m.location_label?.trim()) {
        locSet.add(m.location_label.trim());
      }
    });
    return Array.from(locSet).filter(Boolean);
  }, [machines, isOem]);

  const filteredMachines = useMemo(() => {
    return machines
      .filter((machine) => {
        const q = searchQuery.toLowerCase().trim();
        const matchesSearch =
          !q ||
          (machine.machine_code || '').toLowerCase().includes(q) ||
          (machine.serial_number || '').toLowerCase().includes(q) ||
          (machine.model || '').toLowerCase().includes(q) ||
          (machine.company_name || '').toLowerCase().includes(q) ||
          (machine.location_label || '').toLowerCase().includes(q) ||
          (machine.lease_location_label || '').toLowerCase().includes(q) ||
          (machine.site_name || '').toLowerCase().includes(q);

        const opStatus = (machine.operational_status || 'Idle').toLowerCase();
        const connStatus = (machine.connectivity_status || 'Offline').toLowerCase();
        const matchesStatus =
          statusFilter === 'All' ||
          opStatus === statusFilter.toLowerCase() ||
          (statusFilter.toLowerCase() === 'offline' && connStatus === 'offline');

        const matchesClient =
          clientFilter === 'All clients' ||
          (machine.company_name &&
            machine.company_name.toLowerCase() === clientFilter.toLowerCase()) ||
          machine.organization_id === clientFilter;

        const effectiveLoc = machine.organization_id
          ? (machine.lease_location_label || '').toLowerCase()
          : isOem
          ? (machine.location_label || '').toLowerCase()
          : '';
        const matchesLocation =
          locationFilter === 'All locations' ||
          effectiveLoc.includes(locationFilter.toLowerCase());

        const matchesModel =
          modelFilter === 'All' || machine.model.toLowerCase() === modelFilter.toLowerCase();

        return (
          matchesSearch &&
          matchesStatus &&
          matchesClient &&
          matchesLocation &&
          matchesModel
        );
      })
      .sort((a, b) => {
        const dateA = new Date(a.created_at || '').getTime() || 0;
        const dateB = new Date(b.created_at || '').getTime() || 0;
        if (dateB !== dateA) return dateB - dateA;
        return (b.machine_code || '').localeCompare(a.machine_code || '', undefined, {
          numeric: true,
        });
      });
  }, [machines, searchQuery, statusFilter, clientFilter, locationFilter, modelFilter, isOem]);

  const totalItems = filteredMachines.length;
  const totalPages = Math.max(1, Math.ceil(totalItems / rowsPerPage));
  const startIndex = (currentPage - 1) * rowsPerPage;
  const endIndex = Math.min(startIndex + rowsPerPage, totalItems);
  const paginatedMachines = filteredMachines.slice(startIndex, endIndex);

  const deleteMachine = async (deletingMachine: Machine | null, onCleared: () => void) => {
    if (!deletingMachine) return false;
    setIsDeleting(true);
    try {
      await machinesApi.delete(deletingMachine.id);
      fetchGenRef.current += 1;
      invalidateCachedValue(cacheKey);
      setMachines((prev) => prev.filter((m) => m.id !== deletingMachine.id));
      if (selectedMachine?.id === deletingMachine.id) {
        setSelectedMachine(null);
      }
      setIsLoading(false);
      onCleared();
      onToast({
        message: 'Machine removed from fleet inventory successfully.',
        type: 'info',
      });
      return true;
    } catch (err: any) {
      console.error('Failed to soft delete machine:', err);
      onToast({
        message:
          err?.message ||
          'Failed to delete machine. Machines assigned to clients cannot be removed.',
        type: 'error',
      });
      return false;
    } finally {
      setIsDeleting(false);
    }
  };

  const resetAllFilters = () => {
    setSearchQuery('');
    setStatusFilter('All');
    setClientFilter('All clients');
    setLocationFilter('All locations');
    setModelFilter('All');
    setCurrentPage(1);
  };

  return {
    targetMachineParam,
    setSearchParams,
    machines,
    setMachines,
    organizations,
    isLoading,
    loadError,
    totalCount,
    runningCount,
    idleCount,
    maintenanceCount,
    searchQuery,
    setSearchQuery,
    statusFilter,
    setStatusFilter,
    clientFilter,
    setClientFilter,
    locationFilter,
    setLocationFilter,
    showMoreFilters,
    setShowMoreFilters,
    modelFilter,
    setModelFilter,
    uniqueLocations,
    currentPage,
    setCurrentPage,
    rowsPerPage,
    setRowsPerPage,
    totalItems,
    totalPages,
    startIndex,
    endIndex,
    paginatedMachines,
    selectedMachine,
    setSelectedMachine,
    isDeleting,
    fetchData,
    handleSelectMachine,
    deleteMachine,
    resetAllFilters,
  };
}


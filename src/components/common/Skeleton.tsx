import React from 'react';

export interface SkeletonProps {
  className?: string;
  style?: React.CSSProperties;
}

export const Skeleton: React.FC<SkeletonProps> = ({ className = '', style }) => (
  <div
    aria-hidden="true"
    style={style}
    className={`animate-pulse rounded-md bg-slate-200/80 ${className}`}
  />
);

export interface TableSkeletonRowsProps {
  rows?: number;
  columns: number;
  cellClassName?: string;
}

export const TableSkeletonRows: React.FC<TableSkeletonRowsProps> = ({
  rows = 3,
  columns,
  cellClassName = 'py-3 px-3',
}) => (
  <>
    {Array.from({ length: rows }).map((_, rowIdx) => (
      <tr key={`skeleton-row-${rowIdx}`}>
        {Array.from({ length: columns }).map((__, colIdx) => (
          <td key={`skeleton-cell-${rowIdx}-${colIdx}`} className={cellClassName}>
            <Skeleton
              className={`h-3.5 ${colIdx === 0 ? 'w-16' : colIdx === columns - 1 ? 'w-14 ml-auto' : 'w-24'}`}
            />
          </td>
        ))}
      </tr>
    ))}
  </>
);

export interface ListSkeletonRowsProps {
  rows?: number;
}

export const ListSkeletonRows: React.FC<ListSkeletonRowsProps> = ({ rows = 3 }) => (
  <div className="divide-y divide-surface-hover mt-1" aria-hidden="true">
    {Array.from({ length: rows }).map((_, idx) => (
      <div key={`list-skeleton-${idx}`} className="py-3 flex items-center justify-between gap-3">
        <div className="flex flex-col gap-1.5 min-w-0 flex-1">
          <Skeleton className="h-3.5 w-20" />
          <Skeleton className="h-3 w-44 max-w-full" />
        </div>
        <Skeleton className="h-5 w-16 rounded-full shrink-0" />
      </div>
    ))}
  </div>
);

import React from 'react';
import { CheckCircle2, Circle } from 'lucide-react';

interface PasswordRequirementChecklistProps {
  password: string;
  confirmPassword?: string;
  showMatchCheck?: boolean;
}

export const PasswordRequirementChecklist: React.FC<PasswordRequirementChecklistProps> = ({
  password,
  confirmPassword = '',
  showMatchCheck = true,
}) => {
  const hasLength = password.length >= 12;
  const hasNumber = /[0-9]/.test(password);
  const hasSymbol = /[!@#$%^&*(),.?":{}|<>]/.test(password);
  const passwordsMatch = Boolean(password && confirmPassword && password === confirmPassword);

  const checks = [
    { label: 'At least 12 characters', passed: hasLength },
    { label: 'One number', passed: hasNumber },
    { label: 'One symbol', passed: hasSymbol },
    ...(showMatchCheck ? [{ label: 'Passwords match', passed: passwordsMatch }] : []),
  ];

  return (
    <div className="space-y-1.5 my-3">
      {checks.map((item, idx) => (
        <div key={idx} className="flex items-center gap-2 text-xs transition-colors duration-150">
          {item.passed ? (
            <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 stroke-[2.2]" />
          ) : (
            <Circle className="w-4 h-4 text-gray-300 shrink-0 stroke-[1.8]" />
          )}
          <span className={item.passed ? 'text-emerald-700 font-medium' : 'text-gray-500 font-normal'}>
            {item.label}
          </span>
        </div>
      ))}
    </div>
  );
};


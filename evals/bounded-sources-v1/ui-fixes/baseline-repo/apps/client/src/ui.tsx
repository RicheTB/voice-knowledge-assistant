import { useEffect, useState } from 'react';
import { Api, Requests } from './api';

export function useRequests(api: Api) {
  const [requests] = useState(() => new Requests(api));
  useEffect(() => () => requests.cancel(), [requests]);
  return requests;
}
export function Notice({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <p className={`notice ${error ? 'notice-error' : ''}`} role={error ? 'alert' : 'status'}>{children}</p>;
}
export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="empty">{children}</div>;
}
export const shortHash = (value: string) => `${value.slice(0, 12)}…`;

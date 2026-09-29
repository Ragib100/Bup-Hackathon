import type { Me, Role } from "./types";

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

/** True when the user has at least `role` (admin ⊃ operator ⊃ viewer). The backend enforces it anyway. */
export const hasRole = (me: Me | null | undefined, role: Role) => !!me && (RANK[me.role] ?? -1) >= RANK[role];

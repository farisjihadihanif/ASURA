import { handleAccountGone } from "../services/sessionGone";
import React, { createContext, useContext, useEffect, useState } from "react";
import authService from "../services/authService";
import type { RegistrationOtpRequest } from "../services/authService";
import type { User } from "../types";

interface AuthContextValue {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (identifier: string, password: string) => Promise<User>;
  completeGoogleLogin: () => Promise<User>;
  logout: () => Promise<void>;
  deleteAccount: (confirmation: string) => Promise<void>;
  switchAccount: (userId: string) => Promise<void>;
  addAccount: () => void;
  requestRegistrationOtp: (payload: RegistrationOtpRequest) => Promise<{ challenge_id: string; message: string; expires_in: number }>;
  verifyRegistrationOtp: (challengeId: string, code: string) => Promise<User>;
  updateProfile: (payload: { nama?: string; username?: string; email?: string; avatar_url?: string }) => Promise<User>;
  changePassword: (payload: { current_password?: string; new_password: string; confirm_password: string }) => Promise<{ message: string; has_password: boolean }>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [user, setUser] = useState<User | null>(() =>
    authService.getCurrentUser(),
  );
  const [isLoading, setIsLoading] = useState<boolean>(true);

  const refreshUser = async () => {
    const token = authService.getToken();
    if (!token) {
      setUser(null);
      return;
    }
    try {
      const freshUser = await authService.getMe();
      setUser(freshUser);
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403 || status === 404) handleAccountGone();
      setUser(null);
    }
  };

  useEffect(() => {
    const init = async () => {
      await refreshUser();
      setIsLoading(false);
    };
    void init();
  }, []);

  const login = async (identifier: string, password: string): Promise<User> => {
    const res = await authService.login(identifier, password);
    const fullUser = await authService.getMe().catch(() => res.user);
    setUser(fullUser);
    return fullUser;
  };

  const completeGoogleLogin = async (): Promise<User> => {
    const fullUser = await authService.completeGoogleLogin();
    setUser(fullUser);
    return fullUser;
  };

  const logout = async () => {
    await authService.logout();
    setUser(null);
  };

  const deleteAccount = async (confirmation: string) => {
    await authService.deleteCurrentAccount(confirmation);
    setUser(null);
  };

  const goHome = (u: User) => {
    const destination = u.role === "ADMIN" ? "/admin" : u.role === "LECTURER" ? "/approvals" : "/chat";
    window.location.assign(destination);
  };

  const switchAccount = async (userId: string) => {
    const next = await authService.switchTo(userId);
    if (next) {
      goHome(next);
    } else {
      setUser(null);
      window.location.assign("/login");
    }
  };

  const requestRegistrationOtp = (payload: RegistrationOtpRequest) =>
    authService.requestRegistrationOtp(payload);

  const verifyRegistrationOtp = async (challengeId: string, code: string): Promise<User> => {
    const res = await authService.verifyRegistrationOtp(challengeId, code);
    // Respons register tidak memuat profil lengkap (mis. sia_synced); ambil /me agar popup & status akademik akurat.
    const fullUser = await authService.getMe().catch(() => res.user);
    setUser(fullUser);
    return fullUser;
  };

  const updateProfile = async (payload: { nama?: string; username?: string; email?: string; avatar_url?: string }): Promise<User> => {
    const updated = await authService.updateProfile(payload);
    setUser(updated);
    return updated;
  };

  const changePassword = async (payload: {
    current_password?: string;
    new_password: string;
    confirm_password: string;
  }) => {
    const res = await authService.changePassword(payload);
    await refreshUser();
    return res;
  };

  const addAccount = () => {
    authService.addAccount();
    setUser(null);
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated: Boolean(user && authService.getToken()),
        isLoading,
        login,
        completeGoogleLogin,
        logout,
        deleteAccount,
        switchAccount,
        addAccount,
        requestRegistrationOtp,
        verifyRegistrationOtp,
        updateProfile,
        changePassword,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth harus digunakan di dalam AuthProvider.");
  return ctx;
}

import React, { createContext, useContext, useEffect, useState } from "react";
import authService from "../services/authService";
import type { RegistrationOtpRequest } from "../services/authService";
import type { User } from "../types";

interface AuthContextValue {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (nip_nim: string, password: string) => Promise<User>;
  completeGoogleLogin: () => Promise<User>;
  logout: () => Promise<void>;
  deleteAccount: (confirmation: string) => Promise<void>;
  switchAccount: (userId: string) => Promise<void>;
  addAccount: () => void;
  requestRegistrationOtp: (payload: RegistrationOtpRequest) => Promise<{ challenge_id: string; message: string; expires_in: number }>;
  verifyRegistrationOtp: (challengeId: string, code: string) => Promise<User>;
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
    } catch {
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

  const login = async (nip_nim: string, password: string): Promise<User> => {
    const res = await authService.login(nip_nim, password);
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
    setUser(res.user);
    return res.user;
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

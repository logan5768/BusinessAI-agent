import type { SVGProps } from "react";

type P = SVGProps<SVGSVGElement>;
const S = ({ children, ...p }: P) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" {...p}>
    {children}
  </svg>
);

export const Back = (p: P) => <S {...p}><path d="M15 18l-6-6 6-6" /></S>;
export const Search = (p: P) => <S {...p}><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></S>;
export const Send = (p: P) => <S {...p} fill="currentColor" stroke="none"><path d="M3.4 20.4l17.45-7.48a1 1 0 000-1.84L3.4 3.6a.99.99 0 00-1.39.91L2 9.12c0 .5.37.93.87.99L17 12 2.87 13.88c-.5.07-.87.5-.87 1l.01 4.61c0 .71.73 1.2 1.39.91z" /></S>;
export const Attach = (p: P) => <S {...p}><path d="M21.4 11.1l-8.5 8.5a5.5 5.5 0 01-7.8-7.8l8.5-8.5a3.7 3.7 0 015.2 5.2l-8.5 8.5a1.8 1.8 0 01-2.6-2.6l7.8-7.8" /></S>;
export const Mic = (p: P) => <S {...p}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0014 0M12 18v3" /></S>;
export const Smile = (p: P) => <S {...p}><circle cx="12" cy="12" r="9" /><path d="M8.5 14.5s1.3 2 3.5 2 3.5-2 3.5-2M9 9.5h.01M15 9.5h.01" /></S>;
export const Close = (p: P) => <S {...p}><path d="M18 6L6 18M6 6l12 12" /></S>;
export const Check = (p: P) => <S {...p}><path d="M5 12.5l4.5 4.5L19 7.5" /></S>;
export const Checks = (p: P) => <S {...p}><path d="M2 12.5l4.5 4.5L16 7.5M10.5 15.5l1.5 1.5L21.5 7.5" /></S>;
export const Pin = (p: P) => <S {...p}><path d="M9 4h6l-1 6 3 3v2H7v-2l3-3-1-6zM12 15v6" /></S>;
export const Reply = (p: P) => <S {...p}><path d="M9 14L4 9l5-5" /><path d="M4 9h10a6 6 0 016 6v4" /></S>;
export const Forward = (p: P) => <S {...p}><path d="M15 14l5-5-5-5" /><path d="M20 9H10a6 6 0 00-6 6v4" /></S>;
export const Copy = (p: P) => <S {...p}><rect x="9" y="9" width="12" height="12" rx="2" /><path d="M5 15H4a1 1 0 01-1-1V4a1 1 0 011-1h10a1 1 0 011 1v1" /></S>;
export const Edit = (p: P) => <S {...p}><path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4" /></S>;
export const Trash = (p: P) => <S {...p}><path d="M4 7h16M10 11v6M14 11v6M5 7l1 13h12l1-13M9 7V4h6v3" /></S>;
export const Bell = (p: P) => <S {...p}><path d="M6 8a6 6 0 1112 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 003.4 0" /></S>;
export const BellOff = (p: P) => <S {...p}><path d="M8.7 3A6 6 0 0118 8c0 2.7.5 4.6 1.1 6M17 17H3s3-2 3-9a5.9 5.9 0 01.3-1.8M10.3 21a1.94 1.94 0 003.4 0M2 2l20 20" /></S>;
export const Settings = (p: P) => <S {...p}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83l.06-.06A1.65 1.65 0 004.68 15a1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 112.83-2.83l.06.06A1.65 1.65 0 009 4.68a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 112.83 2.83l-.06.06A1.65 1.65 0 0019.4 9a1.65 1.65 0 001.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z" /></S>;
export const Pencil = Edit;
export const Users = (p: P) => <S {...p}><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75" /></S>;
export const Lock = (p: P) => <S {...p}><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 018 0v4" /></S>;
export const Play = (p: P) => <S {...p} fill="currentColor" stroke="none"><path d="M8 5.14v13.72a1 1 0 001.52.85l11-6.86a1 1 0 000-1.7l-11-6.86A1 1 0 008 5.14z" /></S>;
export const Pause = (p: P) => <S {...p} fill="currentColor" stroke="none"><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></S>;
export const FileIcon = (p: P) => <S {...p}><path d="M14 3H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2V9l-6-6z" /><path d="M14 3v6h6" /></S>;
export const Download = (p: P) => <S {...p}><path d="M12 4v12M7 11l5 5 5-5M5 20h14" /></S>;
export const Up = (p: P) => <S {...p}><path d="M6 15l6-6 6 6" /></S>;
export const Shield = (p: P) => <S {...p}><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" /></S>;
export const Logout = (p: P) => <S {...p}><path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9" /></S>;
export const Menu = (p: P) => <S {...p}><path d="M4 6h16M4 12h16M4 18h16" /></S>;
export const More = (p: P) => <S {...p}><circle cx="12" cy="5" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="12" cy="19" r="1" /></S>;
export const ThumbUp = (p: P) => <S {...p}><path d="M7 11v9H4v-9h3zM7 11l4-7a2 2 0 012 2.5L12.3 10H18a2 2 0 012 2.3l-1.2 6A2 2 0 0116.8 20H7" /></S>;
export const ThumbDown = (p: P) => <S {...p}><path d="M17 13V4h3v9h-3zM17 13l-4 7a2 2 0 01-2-2.5l.7-3.5H6a2 2 0 01-2-2.3l1.2-6A2 2 0 017.2 4H17" /></S>;
export const Plus = (p: P) => <S {...p}><path d="M12 5v14M5 12h14" /></S>;
export const Down = (p: P) => <S {...p}><path d="M6 9l6 6 6-6" /></S>;
export const Poll = (p: P) => <S {...p}><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></S>;
export const Hash = (p: P) => <S {...p}><path d="M4 9h16M4 15h16M10 3L8 21M16 3l-2 18" /></S>;
export const Megaphone = (p: P) => <S {...p}><path d="M3 11v2a1 1 0 001 1h2l5 4V6L6 10H4a1 1 0 00-1 1zM15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13" /></S>;
export const Inbox = (p: P) => <S {...p}><path d="M22 12h-6l-2 3h-4l-2-3H2" /><path d="M5.45 5.11L2 12v6a2 2 0 002 2h16a2 2 0 002-2v-6l-3.45-6.89A2 2 0 0016.76 4H7.24a2 2 0 00-1.79 1.11z" /></S>;
export const Bot = (p: P) => <S {...p}><rect x="4" y="8" width="16" height="12" rx="3" /><path d="M12 4v4M9 14h.01M15 14h.01M2 13v3M22 13v3" /></S>;
export const Camera = (p: P) => <S {...p}><path d="M23 19a2 2 0 01-2 2H3a2 2 0 01-2-2V8a2 2 0 012-2h4l2-3h6l2 3h4a2 2 0 012 2z" /><circle cx="12" cy="13" r="4" /></S>;
export const Image = (p: P) => <S {...p}><rect x="3" y="3" width="18" height="18" rx="2" /><circle cx="8.5" cy="8.5" r="1.5" /><path d="M21 15l-5-5L5 21" /></S>;
export const QrIcon = (p: P) => <S {...p}><rect x="3" y="3" width="7" height="7" /><rect x="14" y="3" width="7" height="7" /><rect x="3" y="14" width="7" height="7" /><path d="M14 14h3v3h-3zM20 14v.01M14 20h.01M17 20h4v-3" /></S>;

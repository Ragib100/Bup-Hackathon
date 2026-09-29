import Layout from "../../components/Layout";

// Every page except /login gets the sidebar + top bar.
export default function MainLayout({ children }: { children: React.ReactNode }) {
  return <Layout>{children}</Layout>;
}

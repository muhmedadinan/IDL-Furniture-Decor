import Header from "../../components/layout/Header";
import Footer from "../../components/layout/Footer";

function HomePage() {
  return (
    <>
      <Header />

      <main className="page-container">
        <h1>IDL Furniture & Decor</h1>
        <p>Welcome to our furniture store.</p>
      </main>

      <Footer />
    </>
  );
}

export default HomePage
import { Link } from "react-router-dom";

const NotFound = () => {
    return (
        <>
            <main className="page-container">
                <h1>404 - Page Not Found</h1>
                <p>The page you are looking for does not exist.</p>
                <br />
                <Link to="/"><b>Go to Home</b></Link>
            </main>
        </>
    );
};

export default NotFound;
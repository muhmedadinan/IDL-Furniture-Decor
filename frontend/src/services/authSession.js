let sessionVersion = 0;
let refreshInFlight = null;

export const markAuthSessionChanged = () => {
    sessionVersion += 1;
};

export const getAuthSessionVersion = () => sessionVersion;

export const refreshAccessTokenOnce = (refreshToken, requestRefresh) => {
    const requestVersion = sessionVersion;

    if (
        refreshInFlight &&
        refreshInFlight.refreshToken === refreshToken &&
        refreshInFlight.sessionVersion === requestVersion
    ) {
        return refreshInFlight.promise;
    }

    const promise = Promise.resolve()
        .then(requestRefresh)
        .then((tokens) => {
            if (
                sessionVersion !== requestVersion ||
                sessionStorage.getItem("refresh_token") !== refreshToken
            ) {
                const error = new Error("Authentication session changed during refresh.");
                error.code = "AUTH_SESSION_CHANGED";
                throw error;
            }

            if (!tokens?.access) {
                throw new Error("Token refresh returned no access token.");
            }

            sessionStorage.setItem("access_token", tokens.access);
            if (tokens.refresh) {
                sessionStorage.setItem("refresh_token", tokens.refresh);
            }
            return tokens.access;
        })
        .finally(() => {
            if (refreshInFlight?.promise === promise) {
                refreshInFlight = null;
            }
        });

    refreshInFlight = { refreshToken, sessionVersion: requestVersion, promise };
    return promise;
};

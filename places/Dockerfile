# The place search image: Photon serving the named places of Switzerland and
# Liechtenstein. Built by places/build.sh, with Photon's jar and the imported
# database as the context; the Java image comes from there, pinned.
ARG JAVA_IMAGE
FROM ${JAVA_IMAGE}

# Photon's search index (OpenSearch, inside the same process) keeps a lock
# and a log in its data directory: it belongs to the user that runs it.
RUN useradd --system --uid 10001 --home-dir /photon photon
WORKDIR /photon
COPY --chown=photon:photon photon.jar /photon/photon.jar
COPY --chown=photon:photon photon_data /photon/photon_data
USER photon

EXPOSE 2322

# The heap's size comes from who runs it (JAVA_TOOL_OPTIONS=-Xmx...).
CMD ["java", "-jar", "photon.jar", "serve", "-listen-ip", "0.0.0.0", "-listen-port", "2322"]

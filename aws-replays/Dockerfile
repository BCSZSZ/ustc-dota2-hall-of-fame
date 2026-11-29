# One arm64 image for the three Lambdas (planner, worker, stratz_job); the function picks the handler.
# Build from the repository root: docker build --platform linux/arm64 -f aws-replays/Dockerfile .

# odota/parser at the commit the replay parse in pages.yml was checked against (2026-11-23).
FROM --platform=linux/arm64 maven:3.9-eclipse-temurin-21 AS parser
RUN git clone https://github.com/odota/parser.git /src \
 && git -C /src checkout 51c934fba40858a6061b4b60bc4b79972d420d8a \
 && mvn -q -f /src/pom.xml -DskipTests package

FROM --platform=linux/arm64 public.ecr.aws/lambda/python:3.12
RUN dnf install -y java-21-amazon-corretto-headless bzip2 zstd && dnf clean all
COPY --from=parser /src/target/stats-0.1.0.jar /opt/parser.jar
RUN pip install --no-cache-dir httpx==0.28.1 pillow==13.0.0
COPY public_maps.py replay_events.py stratz.py match_details.py aws-replays/handlers.py ${LAMBDA_TASK_ROOT}/
CMD ["handlers.worker"]

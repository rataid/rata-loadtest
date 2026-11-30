FROM locustio/locust:2.47.0

WORKDIR /home/locust

# Copy only what Locust needs
COPY tests/ tests/
COPY common/ common/
COPY vm/locust_state_hook.py locust_state_hook.py

ENV PYTHONDONTWRITEBYTECODE=1
ENV RATA_TEST_DATA_FILE=/home/locust/test-data.csv

ENTRYPOINT ["locust", "-f", "tests,locust_state_hook.py", "--class-picker"]


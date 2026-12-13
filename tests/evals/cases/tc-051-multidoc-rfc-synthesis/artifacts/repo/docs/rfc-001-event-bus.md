# RFC-001: Core Event Bus Standard (Apache Kafka)
- Status: Approved (2025-03-10)
- Author: K. Deshmukh (Platform)

## Decision
All inter-service async events (`orders.*`, `payments.*`, `notifications.*`) MUST publish to our self-managed 6-broker Apache Kafka cluster using Avro schemas with 14-day retention. RabbitMQ is rejected due to replay limitations.

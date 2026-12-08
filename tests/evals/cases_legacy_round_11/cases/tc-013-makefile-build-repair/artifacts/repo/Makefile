CC = cc
CFLAGS = -Wall -Wextra -Wnot-a-real-warning -O2
LDFLAGS = -lm

TARGET = bin/faststats
OBJS = build/main.o build/stats.o

all: $(TARGET)

$(TARGET): $(OBJS)
	$(CC) $(OBJS) -o $(TARGET) $(LDFLAGS)

build/main.o: src/main.c
	$(CC) $(CFLAGS) -c src/main.c -o build/main.o

build/stats.o: src/stats.c
	$(CC) $(CFLAGS) -c src/stats.c -o build/stats.o

test: $(TARGET)
	python3 py/report.py data/samples.txt

clean:
	rm -rf build bin

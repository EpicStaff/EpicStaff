import { DEFAULT_SNAKE_ENGINE_CONFIG, SnakeEngine, SnakeEngineConfig } from './snake-engine';

function createEngine(overrides: Partial<SnakeEngineConfig> = {}): SnakeEngine {
    return new SnakeEngine({
        ...DEFAULT_SNAKE_ENGINE_CONFIG,
        columns: 10,
        rows: 10,
        random: () => 0,
        ...overrides,
    });
}

describe('SnakeEngine', () => {
    it('moves one cell per tick, blocks reversals and applies queued turns one per tick', () => {
        const engine = createEngine();

        expect(engine.queueDirection('left')).toBe(false);
        expect(engine.step()).toBe('moved');
        expect(engine.snake[0]).toEqual({ column: 6, row: 5 });
        expect(engine.snake).toHaveLength(4);

        expect(engine.queueDirection('up')).toBe(true);
        expect(engine.queueDirection('down')).toBe(false);
        expect(engine.queueDirection('left')).toBe(true);
        engine.step();
        expect(engine.snake[0]).toEqual({ column: 6, row: 4 });
        engine.step();
        expect(engine.snake[0]).toEqual({ column: 5, row: 4 });
    });

    it('grows and scores when it eats', () => {
        // Snake occupies (2..5, 5); the 53rd free cell in row-major order is (6, 5), right in front of the head.
        const engine = createEngine({ random: () => 52.5 / 96 });
        expect(engine.food).toEqual({ column: 6, row: 5 });

        expect(engine.step()).toBe('ate');

        expect(engine.snake).toHaveLength(5);
        expect(engine.score).toBe(DEFAULT_SNAKE_ENGINE_CONFIG.pointsPerFood);
    });

    it('dies on its own body but may enter the cell the tail is leaving', () => {
        const turnBack = (engine: SnakeEngine) => {
            engine.queueDirection('up');
            engine.step();
            engine.queueDirection('left');
            engine.step();
            engine.queueDirection('down');
            return engine.step();
        };

        expect(turnBack(createEngine({ initialLength: 4 }))).toBe('moved');
        const longer = createEngine({ initialLength: 5 });
        expect(turnBack(longer)).toBe('died');
        expect(longer.isGameOver).toBe(true);
        expect(longer.step()).toBe('over');
    });

    it('dies when it hits a wall', () => {
        const engine = createEngine({ random: () => 0.999 });

        let outcome = engine.step();
        while (outcome === 'moved' || outcome === 'ate') outcome = engine.step();

        expect(outcome).toBe('died');
        expect(engine.isGameOver).toBe(true);
        expect(engine.snake[0].column).toBe(9);
    });

    it.each([0, 0.1, 0.25, 0.5, 0.75, 0.9, 0.999999])('never spawns food on the snake (random %s)', (randomValue) => {
        const engine = createEngine({ columns: 6, rows: 2, initialLength: 3, random: () => randomValue });
        const food = engine.food!;

        expect(engine.snake.some((cell) => cell.column === food.column && cell.row === food.row)).toBe(false);
    });
});

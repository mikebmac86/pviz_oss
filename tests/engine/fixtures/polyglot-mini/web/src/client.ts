import { formatName } from './format';

export class Client {
  greet(name: string): string {
    return `hi ${formatName(name)}`;
  }
}
